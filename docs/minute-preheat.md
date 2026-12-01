# 分钟K按需补齐：打开即补齐 + 盘后自选预热

做T适配度画像（P0-1）依赖近 5 个交易日分钟K，而分钟K是「按需单票落盘」的：没人点过
「获取近 5 日」的票，画像就一直显示"样本不足"。2026-11-23 分区仅 1 个 symbol 就是这个问题。

本文记录两个补齐动作的设计、节流与实测，均不改变全市场分钟采集策略（P1 仍按规划）。

## 为什么不做全量批量采集

- 瓶颈不是数据量而是「首次打开无数据」：5000 只 × 5 日 ≈ 600 万行，走免费源单票接口
  会撞限流，跑一两个小时且易触发源站风控。
- 批量数据只有用于「做T候选池筛股/排名」时才值钱，而那一步必须先过与上证指数的回测校准
  （用户既定规矩）。所以全量采集放到候选池阶段，与回测捆绑推进。

## A. 打开即补齐

用户打开任何个股的做T画像时，如果该票分钟样本不足，后端在**同一请求里顺手排一个后台补齐**，
前端按 12s 间隔轮询，补够后画像与分时图自动出现，用户不需要点任何按钮。

数据流：

1. `GET /api/intraday/t-fit`（或 `/t-signals` 的 `fit` 字段）算出 `insufficient`，
   `reason ∈ {no_minute_data, not_enough_days}` 时调用 `services/minute_backfill.kick()`。
2. `kick()` 只做三件事：判数据源可用 → 冷却/队列检查 → 丢进单线程池，返回
   `queued | cooldown | busy | unsupported`。永不阻塞、永不抛异常。
3. 线程池任务调 `kline_sync.sync_and_persist_minute([symbol], repo, capset, days=5, force_full_days=True)`，
   写盘后 ① 刷新 `kline_minute` 视图 ② **清掉该票的画像缓存**。
4. 前端 `TFitBadge` 在 `insufficient` 时按 `backfill.status` 显示"正在补齐近 5 日分钟K"
   （转圈）或数据源不支持；`tFitPollMs()` 控制在补齐期 12s 轮询、最多 10 次。
5. 画像从"样本不足"变为可用时，单图组件 invalidate `kline-minute` 与 `t-signals`，
   「分时」tab（`StockMultiDayIntradayChart`）在 `syncMinute` 成功后 invalidate `intraday-t-fit`。

### 必须清画像缓存

`compute_t_fit` 有 60s 进程缓存。补齐 1.4s 就完成，但如果不清缓存，用户会在"正在补齐"状态下
干等 60s 才看到结果（实测第一版就是这个表现）。因此新增 `intraday_t_signal.invalidate_fit_cache(symbol)`，
补齐成功后调用。清理后同样条件下 5s 内即出画像。

### 节流

| 项 | 值 | 原因 |
|---|---|---|
| 并发 | 单线程池 max_workers=1 | 免费源（stocksdk）单票接口，不能并发打 |
| 同票冷却 | 600s | 轮询会重复请求，挡住重复拉取 |
| 在途队列 | 8 | 超出返回 busy，前端继续轮询 |
| 回溯窗口 | 5 个交易日 | 与画像窗口一致，源也只提供近 5 日 |

### 与「分时」tab 已有自动补齐的关系

`StockMultiDayIntradayChart` 本来就有基于"本地 session 数不足"的自动补齐（issue #305 的保护逻辑）。
为避免同一票被拉两次，该组件的画像请求带 `auto_backfill=false`，补齐后靠它的 `syncMinute.onSuccess`
刷新画像；`/t-fit` 因此新增 `auto_backfill` 查询参数（默认 true）。

## B. 盘后自选预热

盘后管道新增 Step 2.5b（`services/minute_preheat.preheat()`），紧跟 Step 2.5 之后：

- 收集所有用户自选：`user_data/watchlist.parquet` + `user_data/users/<uid>/watchlist.parquet`，
  按用户前 20 只、总量 120 只截断，去重。
- 先用 `compute_t_fit` 逐票判定缺口，**只补画像确实不足的票**（多数票本地已有 5 日，不重复拉）。
- 逐票串行补 5 日，整体 300s 预算；失败软跳过，不阻断管道。
- 结束后刷新视图并清这批票的画像缓存。

与 Step 2.5 的区别：Step 2.5 要求 `kline.minute.batch` 能力（免费源环境下恒被 skip），
本步骤只认"分钟源是否可拉"（默认 stocksdk 即可），所以免费版也能跑，但只覆盖自选，不碰全市场。

## 实测（2026-12-01，容器内 + 浏览器）

| 场景 | 结果 |
|---|---|
| 300750.SZ 首次补齐（kick） | 2410 行 / 1.4s；无缓存清理前 60s 才出画像 |
| 002594.SZ 首次补齐（kick + 缓存清理） | 3615 行 / 1.4s；5s 后画像可用（60.6 分） |
| 自选预热（7 只中 6 只缺口） | 全部成功，46995 行，7.3s，0 失败 |
| 601318.SH 浏览器首开「分时」tab | 约 10s 内自动补齐并显示画像：74 分 / 适合做T / 均值回归型 / 5 日 1205 根 |

## 限制

- 免费源只有近 5 个交易日分钟，深历史补齐走 `full_minute_data_provider`（另配）。
- 补齐是"用户触发一次、后端补一只"的模式，不做预排全市场；自选预热也只覆盖自选。
- ETF（如 510310.SH）同样能补，但是否适合做T由画像本身判断，不做额外过滤。
- 指数代码仍不支持分钟补齐（`sync_minute_single` 显式拒绝），画像对指数隐藏。

## 代码位置

- `backend/app/services/minute_backfill.py`（新建）：`kick()`、`minute_source_available()`、后台任务。
- `backend/app/services/minute_preheat.py`（新建）：`collect_symbols()`、`preheat()`。
- `backend/app/services/intraday_t_signal.py`：新增 `invalidate_fit_cache()`。
- `backend/app/api/intraday.py`：`_fit_with_backfill()`、`/t-fit` 的 `auto_backfill` 参数、`/t-signals` 的 `fit.backfill`。
- `backend/app/jobs/daily_pipeline.py`：Step 2.5b。
- `frontend/src/components/TFitBadge.tsx`：补齐态文案 + `tFitPollMs()`。
- `frontend/src/components/StockIntradayChart.tsx`：独立 t-fit 查询 + 补齐后重拉。
- `frontend/src/components/StockMultiDayIntradayChart.tsx`：`auto_backfill=false` + 补齐后 invalidate 画像。
- `frontend/src/lib/api.ts`：`TFitProfile.backfill`、`intradayTFit(symbol, date, autoBackfill)`。
