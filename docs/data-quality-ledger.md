# 数据质量台账（阶段 0）

对应规划：`docs/lianban-archive-learning-plan.md` 阶段 0。

## 目标与边界

阶段 0 只做“数据全不全、缺什么、什么时候抓的、失败会不会重试”的观测层：

- 新增日级 / 数据集级 manifest，不改现有 `kline_*` 的 Parquet 表结构。
- 盘后管道成功、阶段软失败、任务异常 / 取消都留 manifest。
- 失败或空返回不覆盖已确认的 `ok` 数据。
- 缺口进入重试队列，下一次盘后管道把最近 5 天内到期的缺口并入拉取起点。
- 管理员数据页新增“数据健康”面板；连板梯队、指数、市场指标三页在 `partial` / `failed` 日显示覆盖提示。

不做阶段 1 的涨停事件字段、历史相似日、分时多股对齐、全市场分钟归档和封单横单。

## 落盘与字段

```text
data/quality/date=YYYY-MM-DD/manifest.json
```

```json
{
  "date": "2026-12-02",
  "generated_at": "2026-12-03T16:51:48+08:00",
  "datasets": {
    "stock_daily": {
      "key": "stock_daily",
      "label": "股票日K",
      "status": "ok",
      "expected_count": 5578,
      "actual_count": 5575,
      "missing_count": 4,
      "missing_symbols": ["...最多 200 条"],
      "missing_truncated": false,
      "extra_count": 1,
      "extra_symbols": ["..."],
      "source": "fuyao",
      "updated_at": "...",
      "fetched_at": "...",
      "raw_path": "kline_daily/date=2026-12-02/part.parquet",
      "raw_size": 123,
      "raw_sha256": "...",
      "stage_error": null,
      "stale": false,
      "last_ok_at": "...",
      "last_attempt": {
        "status": "failed",
        "at": "...",
        "note": "...",
        "source": "..."
      },
      "retry": {
        "status": "pending",
        "attempts": 1,
        "next_retry_at": "...",
        "last_attempt_at": "...",
        "last_error": "..."
      },
      "note": "..."
    }
  }
}
```

状态：

| 状态 | 含义 |
|---|---|
| `ok` | 达到完整度阈值 |
| `partial` | 有缺口或阶段软失败，但仍有可用数据 |
| `failed` | 当日应有数据却一条都没有，或任务整体中止 |
| `empty` | 没有应覆盖集合，也没有实际数据（非交易日 / 未采集） |
| `unknown` | 缺少预期池，无法判断完整度 |
| `skipped` | 本次管道未启用该数据集 |

覆盖规则：

- `failed` / `empty` 不覆盖已确认的 `ok`：保留旧计数、旧 raw、旧来源，另记 `stale=true` 和 `last_attempt`。
- `partial` 可以覆盖 `ok`（数据确实不完整），但保留 `last_ok_at` 便于回溯。
- `ok` 覆盖 `failed`。
- 已确认 `ok` 后本次 `skipped` 也保留 `ok`，只记 `last_attempt=skipped`，避免关闭开关后历史完整日变成“未启用”。

## 预期标的池

| 数据集 | 预期池 | 判定 |
|---|---|---|
| `stock_daily` | 该日前最近 20 个 `kline_daily` 分区 symbol 并集；不足 5 个时退回最近 20 个含当日的分区 | 缺失率 > 3% 判 `partial`；低于阈值仍记录缺口，供人工核对停牌 / 退市 |
| `stock_enriched` | 当日 `kline_daily` 中 `open/high` 为正的 symbol | 任何缺失判 `partial` |
| `index_daily` | `instruments_index` 全量（当前 599） | 任何缺失判 `partial` |
| `index_enriched` | 当日 `kline_index_daily` symbol | 任何缺失判 `partial` |
| `etf_daily` | `etf_flow.CORE_ETFS` 核心清单（当前 20） | 任何缺失判 `partial` |
| `etf_enriched` | 当日 `kline_etf_daily` symbol | 任何缺失判 `partial` |

股票日 K 用“最近 20 个分区并集”而不是 `instruments` 全量，原因是维表包含未上市、长期停牌、退市标的，直接算会把正常无成交标的变成每日缺口。3% 阈值用于区分正常停牌和真实故障，低于阈值的缺口仍写入 `missing_symbols`，不会静默吞掉。

## 抓取与重试路径

1. `daily_pipeline.run_now()` 在 task 末尾调用 `data_quality.capture_day(today)`：
   - 正常盘后只记当天。
   - 有缺口重试 / 手动 `override_start_date` 时，补记被拉取区间，最多回看 30 天。
2. 管道抛 `PipelineStageError` 前已写 manifest，阶段错误映射到对应数据集：
   - `sync_daily` → 股票日 K
   - `compute_enriched` → 股票指标
   - `index/etf sync` → 指数 / ETF
   - `sync_index_market` → 只影响指数，不影响 ETF
   - `ETF adj_factor` → 只影响 ETF
3. `trigger_pipeline_job` 在异常 / 取消路径调用 `capture_day(..., stage_errors=["pipeline abort: ..."])`，保证没有“任务失败但无台账”。`PipelineStageError` 由 `run_now` 在抛错前写 manifest，API 层不再二次 capture，避免把未受影响的数据集误降为 `partial`。
4. 重试队列：
   - `retry.status=pending` 的最早到期日按数据集隔离消费。
   - 只消费最近 5 天；更早的缺口保留，由管理员手动“立即重试该日”。
   - 连续 3 次失败标 `exhausted`，不会无限重试。
   - `next_retry_at` 默认 +15 分钟，下一次盘后管道看到已到期即并入 `start_date`。
5. 管理员“立即重试该日”复用 `POST /api/kline/repair_daily`，从该日起补拉并重算指标，不新造修复逻辑。

## API

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| `GET` | `/api/data/quality?days=N` | 管理员 | 最近 N 日概览、summary、待重试队列 |
| `POST` | `/api/data/quality/scan?days=N` | 管理员 | 按当前分区回填最近 N 日 manifest，不触发拉取 |
| `GET` | `/api/data/quality/day/{YYYY-MM-DD}` | 登录用户 | 公开日级覆盖摘要，只返回状态 / 缺口数量 / 说明，不含标的清单和原始路径 |

## 管理端“数据健康”

`frontend/src/components/data/DataHealthPanel.tsx`：

- 最近 10 个交易日 × 6 个数据集着色矩阵；每个单元格下方显示数据更新时间。
- 单元格显示实际 / 应有、缺口数、`stale` 标记，以及该数据集分区实际落盘时间。
- 点开看缺失标的（最多 200）、来源、数据更新时间、台账记录时间、raw 路径 / 大小 / SHA-256、阶段错误、重试次数。
- `partial` / `failed` / `stale` 日可“立即重试该日”。
- 顶部 summary：完整 / 不完整 / 失败 / 待重试；底部列出重试队列前 5 条。
- 面板提示“日期为数据所属交易日，单元格下方为各数据集分区实际落盘时间”，避免把六个数据集误读成同一时刻更新。
- `updated_at` 取分区 Parquet 文件的最大 mtime；旧 manifest 未存该字段时，`overview` 按当前分区 mtime 只读回填。
- 数据页内由 `DataPanel` 在“数据画像”之后、“同步历史”之前渲染，仅管理员可见。

公开连板页：

- `LimitUpLadder` 查询当日公开覆盖摘要。
- `partial` / `failed` 日在列表上方提示“当日数据覆盖不完整 / 抓取失败”，并明确“空值/0 不代表真实无涨停”。
- 空数据分支同样显示提示，避免把未采集日误读为 0 家涨停。

## 验收记录

真实数据（容器 `/app/data`，2026-12-02）：

| 数据集 | 状态 | 实际 / 应有 | 缺口 |
|---|---|---|---|
| 股票日K | `ok` | 5575 / 5578 | 4 只无成交，低于 3% 阈值 |
| 股票指标 | `ok` | 5575 / 5575 | 0 |
| 指数日K | `partial` | 598 / 599 | `399289.SZ` |
| 指数指标 | `ok` | 598 / 598 | 0 |
| ETF日K | `ok` | 20 / 20 | 0 |
| ETF指标 | `ok` | 20 / 20 | 0 |

验证：

- `backend/tests/test_data_quality.py`：10 项通过（partial / ok 阈值 / 失败不覆盖 ok / ok 覆盖 failed / 概览 summary / 重试队列 / skipped 保留 / 公开摘要不泄露标的 / 阶段错误只影响指数）。
- 同一测试组合：`test_data_quality.py`、`test_data_integrity.py`、`test_pipeline_status.py`、`test_pipeline_pull_types.py` 共 60 项通过（含质量台账 10 项，其余相关回归 50 项）。
- 前端 `npm run build` 通过。
- 容器内 `data_quality.day_public('2026-12-02')` 返回 `overall=partial`，只包含 `index_daily` 缺口 1，不含 `missing_symbols` / `raw_path`。
- 容器重启后 `/api/data/quality/day/2026-12-02` 路由已注册；未登录返回 401 是全局会话中间件行为，登录用户可访问。

## 指数零成交日与停牌过滤（2026-12-03）

指数日 K / ETF 日 K 不再套用个股的停牌过滤。

- 个股：`kline_sync._normalize_daily(drop_halt=True)` 继续按 `open==0 & high==0` 或 `volume==0 & amount==0` 丢弃停牌日，防止污染 MA/ATR。
- 指数 / ETF：`sync_and_persist_index_daily`、`sync_and_persist_etf_daily` 传 `drop_halt=False`。原因是债券指数常有整日零成交、零成交额的**合法** bar（收盘价沿用平盘），按停牌丢弃会让指数序列出现空洞，台账也会误判为缺口且永远重试不回来。
- 指标层同口径：`compute_enriched(..., drop_halt=False)` 也跳过停牌过滤，否则日K补齐了、`index_enriched` 仍会少一只，台账继续 `partial`。

真实案例：`399289.SZ 碳中和债` 2026-12-02 的 bar 为开高低收 `124.509`、`volume=0`、`amount=0`，被旧逻辑当作停牌删除 → `index_daily` 长期 `598/599 partial`。`399299.SZ 深信中低` 在 11-11、11-13、11-23、11-30、12-01 同理。

新入维表自动回补：

- `sync_index_instruments` 对比同步前后的指数代码集合，新增代码 ≤ 100 只时自动回补最近 400 天日 K（覆盖 MA250 所需历史），只补新代码，不动其余标的。
- 超过 100 只视为首次建库 / 大换血，跳过自动回补，交给盘后管道全量同步，避免 instruments 作业里跑重任务。
- 回补失败只记 WARNING，不阻断维表同步；缺口由次日台账暴露。

一次性回补脚本 `backend/scripts/backfill_index_daily.py`（merge-upsert，可重复执行）：

```bash
.venv/bin/python -m scripts.backfill_index_daily \
    --symbols 399289.SZ,399299.SZ --start 2023-01-01
```

2026-12-03 实测：

- 6 只新入维表指数（`932000.SH`、`988006/988007/988106/988107.SZ`、`988201.SZ`）回补 2025-11-01 起，+1590 行，11-06～11-13 从 592～593 恢复为 599。
- 2 只债券指数回补 2023-01-01 起，+1898 行，12-02 与 11-30、12-01 恢复为 599；`399289.SZ` 12-02 的零成交 bar 已入库。
- `test_index_daily_zero_volume.py`：5 项通过（个股仍过滤 / 指数保留 / 指数同步传参 / ETF 同步传参 / 新代码触发回补）；`test_data_quality.py` + `test_data_integrity.py` 47 项通过。

## ETF 复权因子（2026-12-03）

ETF 复权因子从“每天 0/20”改为由天天基金分红送配页推导。

问题：TickFlow 免费档 `adj_factor` 无权限，自建扶摇源只覆盖 A 股（`asset_type != "stock"` 直接返回空），ETF 因此长期拿不到因子，分红 / 份额折算后复权价与回测留下跳空，且不报错。

数据来源与口径（`backend/app/services/etf_adj_factor.py`）：

- 页面 `https://fundf10.eastmoney.com/fhsp_{code}.html`，解析两张表：分红送配（除息日 / 每 10 份派现金）、拆分详情（拆分折算日 / 类型 / 比例）。
- 分红：`ex_factor = 前收 / (前收 - 每份现金)`，前收取本地 ETF 日K上一交易日收盘，事件日取除息日（非交易日顺延）。
- 拆分 / 折算：`ex_factor = 折算比例`（`1:2` → `2.0`），生效日取折算日的**下一个交易日**（T 登记、T+1 除权）。
- 早于本地序列起点的事件直接跳过：它只对所有历史价格同比缩放，不影响相对涨跌，也没有前收可算。
- 结果写入 `adj_factor_etf/all.parquet`（`symbol/trade_date/ex_factor`，与股票因子同结构），merge-upsert。

调用链：

- `index_sync.sync_etf_adj_factor` 先走天天基金源；页面全部抓取失败时才回退旧通道（自定义 provider → TickFlow），新源不需要 `Cap.ADJ_FACTOR`。
- 盘后管道原先的 `capset.has(Cap.ADJ_FACTOR)` 门槛已去掉，避免免费档直接跳过 ETF 因子。
- 只有真正新增 / 改值的事件才算“受影响标的”，避免每天触发一次无谓的全量重算。

一次性同步 + 重算脚本 `backend/scripts/sync_etf_adj_factor.py`：

```bash
.venv/bin/python -m scripts.sync_etf_adj_factor          # 同步因子并用完整本地历史重算 enriched
.venv/bin/python -m scripts.sync_etf_adj_factor --no-recompute
```

2026-12-03 实测：

- 20/20 只抓取成功，命中窗口内 12 条事件（9 只 ETF），写入 12 行。
- 复权跳空消除：`510300.SH` 2026-01-19 原始 `-2.49%` → 复权 `+0.04%`；`512480.SH` 2026-07-03 `-50.70%` → `-1.41%`；`159995.SZ` 2026-07-07 `-50.12%` → `-0.23%`；`510050.SH` 2026-12-02 `-1.89%` → `-0.14%`。
- 重算后 20 只 ETF 的最新一日复权收盘与原始收盘完全一致（前复权不改变最新价）。
- 重复执行新增 0 行、受影响 0 只，不再重算。

## 盘后管道健壮性（2026-12-03）

两处“跑了但白跑 / 失败了不补”的问题。

**1. 指数补全阶段空转 31 分钟**

`index_market_sync.sync_recent` 原先对 `instruments_index` 全量 599 只逐个打东财。管道前面的 TickFlow 阶段已把当日 599 只补齐时，这一步仍然全量重拉：2026-12-03 那次耗时 31 分钟、586 只失败，还顺带触发限流。

现在：当日分区已存在（`_latest_local_date == end`）时，先读 `kline_index_daily/date=<end>/part.parquet` 拿已覆盖代码，只请求缺失的；一只不缺直接返回 `status=skipped`。返回值新增 `skipped_covered`，管道的 `599/599` 报表把“已覆盖跳过”计入成功，不再显示成失败。

实测（2026-12-03，599 只全覆盖）：`skipped_covered=599`，耗时 0.08 秒。

**2. 管道失败后没有任何自动重试**

15:35 的盘后管道失败或部分失败时，只写台账，要等次日 15:35 才重跑，盘后数据整天不可用。

现在：调度器新增 `auto_retry_after_pipeline`，在管道开始时间 + 90 分钟后（默认 17:05，随 `pipeline` 偏好时间平移）检查当日台账：

- `overall` 为 `failed` / `partial` 才重跑，`ok` / `empty` / 无台账直接跳过；
- 重跑走 `run_repair_daily(start=today)`，与管理员“立即重试该日”同一条路径，执行期间暂停实时行情；
- 复用 `_run_tracked` 的单飞与执行槽：管道还没跑完或手动补抓中会直接跳过，不会并发写 parquet；
- 每天只尝试一次，失败不再连环重试。

测试：`test_index_market_skip.py` 2 项（全覆盖不请求 / 只补缺失代码）、`test_auto_retry.py` 4 项（partial 触发 / ok 跳过 / 无台账跳过 / 无批量权限跳过），连同 ETF 因子、指数零成交、台账、完整性与管道状态测试共 84 项通过。

## 覆盖提示推广（2026-12-03）

原来只有连板页在数据不完整时提示，指数页、市场指标页照常展示残缺数据，容易把缺口当行情。

- 提示抽成共享组件 `frontend/src/components/CoverageNotice.tsx`：`partial` / `failed` 时展示一行告警，列出缺口数据集与缺失数量，再拼一段页面级说明。
- 组件按 `keys` 只看本页依赖的数据集，避免别处的缺口在本页误报（例如股票日K缺 5 只不会在指数页弹条）。
- 接入位置：连板梯队（全部数据集，文案“空值/0 不代表真实无涨停”）、指数页（`index_daily` / `index_enriched`）、市场指标页（指数 + 股票四个数据集，文案说明缺口会让读数滞后一天）。
- 触发日期：指数页取当日（北京时间），市场指标页取指标 `as_of`，没有 `as_of` 时回落到当日；`ok` / 无台账不渲染。

验收：真实页面在 `overall=ok` 的 2026-12-03 不弹条；把该日 `index_daily` 临时标为 `partial` 后，指数页与市场指标页均显示“当日数据覆盖不完整 / 指数日K缺3”并带各自文案，恢复台账后不再出现（manifest md5 前后一致）。组件 4 项测试覆盖无数据、全 ok、无关数据集过滤、相关缺口、failed 标题。

## 覆盖提示推广到看板 / 策略 / 个股（管理员优先，2026-12-03）

上一轮只覆盖连板、指数、市场指标三页，看板、策略、个股分析仍会把 `partial` 当完整数据展示。本轮把提示推到这三页，但**先只对管理员可见**，避免把内部数据质量细节直接暴露给普通用户。

- 新增 `frontend/src/components/AdminCoverageNotice.tsx`：内部调 `useIsAdmin()`，只有 `role=admin` 才发 `GET /api/data/quality/day/{date}` 请求并渲染 `CoverageNotice`；管理员鉴权未加载完成（`undefined`）时按非管理员处理，不发请求、不渲染。
- 接入位置与日期口径：
  - 看板 `Dashboard.tsx`：日期取当前展示的 `currentDate`（`selectedDate ?? data.as_of`），`keys` 为股票 / 指数 / ETF 的 daily 与 enriched 六个数据集，文案“看板基于盘后数据，缺口会让涨跌分布与情绪分失真”。
  - 策略 `Screener.tsx`：日期取策略结果的 `asOf`，为空时回落当日；只关心 `stock_daily` / `stock_enriched`，文案“策略命中基于 enriched 表，当日缺口会让命中数偏少”。
  - 个股分析 `StockAnalysis.tsx`：日期取当日（北京时间），同样只看股票两个数据集，文案“个股分析基于日K与 enriched 表，缺口会让指标与信号滞后”。
- 三页都放在页面头部第一屏内，提示条不进入滚动区域之外，避免管理员必须翻到底才知道当天数据有问题。

验收：把 2026-12-03 的 `stock_daily` 临时改为 `partial / missing_count=3`，三个页面（`/`、`/screener`、`/stock-analysis`）均显示“当日数据覆盖不完整 / 股票日K缺3 + 各自文案”；恢复台账后三页均不再出现，`manifest.json` md5 前后一致（`07e16039ae5390dc463d08759ab46214`）。`AdminCoverageNotice.test.tsx` 3 项覆盖非管理员不请求不渲染、鉴权未完成不请求、管理员在缺口日展示本页相关提示。

## 涨跌停口径变更与 enriched 重算（2026-12-04）

创业板 2020-08-24 注册制改革前的涨跌幅口径修复（详见 `upstream-review-2026-12.md` §2.1）改的是“历史判定规则”，enriched 里已落盘的 `consecutive_limit_ups/downs` 不会自动跟着变，必须重算。

- 脚本：`scripts/rebuild_enriched.py`（容器内 `/app/.venv/bin/python scripts/rebuild_enriched.py`）。
  - 不带参数 = 全量重算：读全部 `kline_daily` + `adj_factor`，重写 `kline_daily_enriched` 约 5,000 个日期分区。实测 275 秒、1,605 万行。
  - `--symbols 300750.SZ,300059.SZ` = 只对这些标的重算并合并回已有分区；全部分区文件 mtime 都会变，但其它标的值不变，不能用来验证全局口径。
- 执行顺序：确认没有 pipeline job 在跑 → 跑脚本 → `docker restart tsp`（丢弃进程内缓存与 DuckDB 旧视图）。
- 验收口径：抽一个改革前的涨停日（如 2020-08-21），创业板 `consecutive_limit_ups>0` 的标的数应大于 0（重算前为 0，重算后 24）。

同类变更（复权因子口径、涨停价取整规则、ST 判定规则）都应走同一条路径，不要只改代码不重算历史。

## 已知限制

- 覆盖提示目前仍是“管理员可见”状态：普通用户看到的页面不会提示 `partial`，只是靠后端接口降级返回已有数据。后续若要放开，只需把页面里的 `AdminCoverageNotice` 换成直接传 `quality` 的 `CoverageNotice`，不需要改后端。
- 当前管道只保留规范化后的 Parquet，没有供应商原始响应；`raw_path` 指向 Parquet 分区，`raw_sha256` 是分区文件哈希，不是原始 HTTP 响应哈希。
- `source` 是“管道来源组合”标注（如 `fuyao`、`tickflow/东财`、`本地计算`），不是逐请求供应商审计。
- 指数“长期缺 1 只”已定位为债券指数零成交日被停牌过滤误删，修复后不再复现；若后续再出现同类 `partial`，先查是否又走了 `drop_halt=True` 的同步路径。
- 股票日 K 的 3% 阈值是启发式：大幅停牌 / 退市潮可能超过阈值，需结合 `missing_symbols` 人工判断。
- 重试只覆盖最近 5 天；更早缺口不自动回补，避免盘后管道每天全量拉历史。
- 管理员“立即重试该日”会从该日起跑完整盘后管道，可能较慢；目前没有单数据集级重试按钮。
- ETF 因子依赖天天基金页面结构（`<tr>` 表格正则解析），页面改版会解析出 0 条事件并让因子停在旧值，目前只有 WARNING 日志与台账 `etf_daily` 间接暴露，没有独立告警；覆盖范围也仅 `CORE_ETFS` 20 只，其余 1800+ 只 ETF 没有日K，自然也没有因子。
