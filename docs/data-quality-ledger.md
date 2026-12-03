# 数据质量台账（阶段 0）

对应规划：`docs/lianban-archive-learning-plan.md` 阶段 0。

## 目标与边界

阶段 0 只做“数据全不全、缺什么、什么时候抓的、失败会不会重试”的观测层：

- 新增日级 / 数据集级 manifest，不改现有 `kline_*` 的 Parquet 表结构。
- 盘后管道成功、阶段软失败、任务异常 / 取消都留 manifest。
- 失败或空返回不覆盖已确认的 `ok` 数据。
- 缺口进入重试队列，下一次盘后管道把最近 5 天内到期的缺口并入拉取起点。
- 管理员数据页新增“数据健康”面板；公开连板页在 `partial` / `failed` 日显示覆盖提示。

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

## 已知限制

- 当前管道只保留规范化后的 Parquet，没有供应商原始响应；`raw_path` 指向 Parquet 分区，`raw_sha256` 是分区文件哈希，不是原始 HTTP 响应哈希。
- `source` 是“管道来源组合”标注（如 `fuyao`、`tickflow/东财`、`本地计算`），不是逐请求供应商审计。
- 指数长期缺 1 只时，每日都会是 `partial`，3 次后 `exhausted`；这属于真实持续缺口，需人工确认是否应从预期池剔除。
- 股票日 K 的 3% 阈值是启发式：大幅停牌 / 退市潮可能超过阈值，需结合 `missing_symbols` 人工判断。
- 重试只覆盖最近 5 天；更早缺口不自动回补，避免盘后管道每天全量拉历史。
- 管理员“立即重试该日”会从该日起跑完整盘后管道，可能较慢；目前没有单数据集级重试按钮。
