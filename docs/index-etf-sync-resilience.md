# 指数 / ETF 盘后同步限流容灾（2026-12-03）

## 1. 现象

2026-12-02 盘后任务 `b521a95749` 最终状态为 `succeeded`，但数据侧出现明显缺口：

- `kline_index_daily` 12-02 分区只有 **100 / 599** 个指数；12-01 为 598 个。
- 任务日志中有 `index market sync: 91 symbols, 728 rows, 8/8 parts, 508 failed`，但 `stage_errors` 为空，任务仍被判成功。
- `etf_flow/daily.parquet` 12-01、12-02 均未写入，导致 `market_metrics` 的 ETF 相关列缺失。

即“大量标的失败，但管道只报告成功数，最终仍标记成功”。

## 2. 根因

1. **东财接口限流断连**：`push2his.eastmoney.com` 在连续请求 599 个指数时返回 `RemoteDisconnected('Remote end closed connection without response')`。
2. **请求节流不足**：指数同步默认 `sleep_s=0.05`，599 个标的约 30 秒打完；ETF 量能同步在失败路径直接 `continue`，没有 sleep，20 只 ETF 瞬时打满。
3. **单标的失败被当成软失败**：`index_market_sync.sync_recent` 只累计 `failed` 数量，不返回失败代码；`daily_pipeline` 只输出成功数和行数，无法判断缺口规模。
4. **没有兜底数据源**：东财失败后没有切换到 TickFlow，指数和 ETF 量能都直接留空。

## 3. 修改

### 3.1 `backend/app/services/index_market_sync.py`

- `fetch_symbol` 增加 `retries=2`、`backoff_s=0.8` 的指数退避重试；仅网络异常重试，接口正常返回但 `klines` 为空（停牌/无当日行情）不重试。
- `sync_recent` 默认 `sleep_s` 从 `0.05` 提高到 `0.2`。
- 返回值新增 `attempted`、`failed_symbols`、`end`；失败时日志打印失败数量和前 20 个代码。

### 3.2 `backend/app/jobs/daily_pipeline.py`

- `sync_index_market` 读取 `failed_symbols`，失败标的使用 TickFlow 分批兜底：
  - 调用 `index_sync.sync_and_persist_index_daily`；
  - 每批 50 个，时间窗口最近 10 天。
- 兜底后读取 `kline_index_daily` 最新分区，按 `symbol` 实测剩余缺口。
- 阈值 `allowed = max(5, int(attempted * 0.02))`：剩余缺失超过阈值时写入 `stage_errors`，任务终态为 failed，避免“508 个失败仍报成功”。
- 进度消息改为输出 `成功/尝试`、失败数、TickFlow 兜底行数、剩余缺失数。

### 3.3 `backend/app/services/etf_flow.py`

- `sync` 默认 `sleep` 从 `0.2` 提高到 `0.4`；把 sleep 放进 `finally`，失败时也等待，避免 20 只 ETF 连续瞬时请求。
- 新增 `_tickflow_fallback(codes, start, end=None)`：
  - 东财失败时用 TickFlow 批量补 ETF 成交额；
  - 输出 `date / symbol / name / close / amount_yi` 长表；
  - 与 `etf_flow` 现有 schema 对齐，按 `(date, symbol)` 去重。
- `sync` 在东财失败后调用 TickFlow 兜底，返回新增 `fallback_rows`；剩余失败代码仍写入 `failed_codes`。
- `market_metrics_sync.rebuild` 调用 `etf_flow.sync` 时，即使东财仍被限流，也能通过兜底把 ETF 指标补上。

## 4. 验证

### 4.1 语法与导入

```bash
python3 -m py_compile \
  backend/app/services/index_market_sync.py \
  backend/app/services/etf_flow.py \
  backend/app/jobs/daily_pipeline.py
```

通过；容器临时目录内 `from app.jobs import daily_pipeline` 可正常导入。

### 4.2 指数重试与失败明细

在容器临时目录 `/tmp/newapp` 用新代码测试：

```text
fetch_symbol('000300.SH', '20261202', '20261202', retries=1)
-> shape (0, 0), 1.3s（两次请求 + 0.8s 退避）

sync_recent(tmp, ['000300.SH', '000852.SH'], sleep_s=0.1)
-> {'status': 'empty', 'attempted': 2, 'symbols': 0, 'failed': 2,
    'failed_symbols': ['000300.SH', '000852.SH'], 'end': None}
```

说明重试、失败代码返回均生效。

### 4.3 ETF TickFlow 兜底

```text
_tickflow_fallback(['510300', '513100'], '20261120')
-> 18 行，5 列
```

包含 2026-12-01 的 `510300 amount_yi=75.1929`，2026-12-02 的 `510300 amount_yi=43.02`。

完整 `etf_flow.sync(tmp, days=10)` 在东财 20 只全部失败时：

```text
{"written": 560, "rows_new": 560, "failed": 0, "failed_codes": [],
 "fallback_rows": 560, "as_of": "2026-12-02"}
```

落盘后 2026-12-02 有 20 行，证明兜底路径能独立完成当日 ETF 量能。

### 4.4 管道兜底函数

```text
index_sync.sync_and_persist_index_daily(
    repo, capset,
    start_date=2026-12-02, end_date=2026-12-02,
    symbols_override=['000300.SH', '000852.SH'],
)
-> rows 2
```

证明 `daily_pipeline` 使用的 TickFlow 指数兜底函数可用。

### 4.5 数据修复结果（2026-12-02）

- `kline_index_daily` 12-02：从 100 补到 **597 / 598**，仅 `399289.SZ` 缺失；该标的 12-01 有数据、12-02 无成交返回，按停牌/无行情处理。
- `kline_index_enriched` 12-02：597 行，OHLC 无坏值、无重复、无空值。
- `kline_etf_daily` 12-02：20 / 20 个核心 ETF。
- `etf_flow/daily.parquet`：补入 12-01、12-02 共 40 行；12-02 篮子成交额 **608.3335 亿**，12-01 为 **619.0191 亿**。
- `market_metrics` 重算后 5322 行，12-02 这一行 43 列全部非空；`etf_amount_yi=608.3335`、`etf_ratio20=1.048928`、`etf_ratio60=1.373118`、`etf_breadth=10.0`。

## 5. 运维注意

- 后端代码在镜像内，不在宿主机 bind mount；修改后必须重建镜像并重启容器才生效。
- 重建时必须保留 `/Users/yujian/aicoding/aistock/tsp-data:/app/data` 数据挂载、`.env` / `tiers.yaml` 挂载和 `127.0.0.1:3018:3018` 端口映射。
- 指数缺失阈值是 `max(5, 2%)`：少量停牌/退市标的不会把任务判失败；大面积限流会判失败，需看日志中的 `failed symbols`。
- ETF 净值 `513050`、`513100` 12-02 缺失属于源端 T+1 披露延迟，不是同步管道错误；份额 `shares.parquet` 当日 16/16 完整。
- 下次若东财再次限流，正常路径仍会先尝试东财；失败后由 TickFlow 兜底。若 TickFlow 也失败，任务会按阈值报 failed，不会再静默成功。
