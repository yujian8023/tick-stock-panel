# 连板梯队 12-25 涨停漏判：维表涨跌停价过期修复（2026-12-25）

## 现象

2026-12-25 盘后，盛和资源（600392.SH）明显首板，但连板梯队没有收录。进一步核对发现同一天还有 3 只首板被漏：

| 代码 | 名称 | 12-24 收盘 | 12-25 收盘 | 理论涨停价 | 维表旧 `limit_up` |
|---|---|---:|---:|---:|---:|
| 600392.SH | 盛和资源 | 14.23 | 15.65 | 15.65 | 15.96 |
| 002012.SZ | 凯恩股份 | 5.18 | 5.70 | 5.70 | 5.71 |
| 002882.SZ | 金龙羽 | 19.11 | 21.02 | 21.02 | 21.10 |
| 300340.SZ | 科恒股份 | 6.84 | 8.21 | 8.21 | 8.29 |

接口 `GET /api/screener/limit-ladder?as_of=2026-12-25` 当时返回 `limit_up=26`，页面默认筛选后只显示 22 张卡片。

## 根因

`instruments.parquet` 的 `limit_up/limit_down` 在盘前同步时，实际还是**上一交易日**的涨跌停价，但 `as_of` 被写成了当天。例如盛和：

- 旧值 `15.96 = 14.51 × 1.1`，14.51 是 12-23 收盘；
- 12-25 理论涨停价 `15.65 = 14.23 × 1.1`；
- 两者相差 `1.98%`，刚好落入 pipeline 原来的 `_AUTHORITATIVE_TOLERANCE = 0.02`（2% 相对容差）；
- pipeline 把旧值当权威价，`close 15.65 < 15.96 - 0.005`，于是 `signal_limit_up=false`、`consecutive_limit_ups=0`。

全市场抽查 5571 只有效标的中，只有 242 只的维表价与理论价完全一致；1939 只偏高、1988 只偏低。2% 容差看似很紧，实际足以吞掉一个涨跌停板。

凯恩股份还说明“把容差收紧到 1 分钱”也不够：旧值 5.71 与理论价 5.70 只差 1 分钱，仍会被采纳。因此权威价必须**分毫不差**，或者直接不用维表有限值、回退理论价。

## 改动

| 文件 | 改动 |
|---|---|
| `backend/app/indicators/pipeline.py` | 新增模块级 `_AUTHORITATIVE_PRICE_MAX_DEVIATION = 0.001`；历史路径 `_compute_limit_signals` 与实时路径 `_compute_limit_signals_today` 都改为绝对偏差 ≤ 0.001 才采信维表价，删除 2% 相对容差 |
| `backend/app/price_limits.py` | 新增单值函数 `limit_price(previous, limit_pct, *, up)`，整数分 half-up，与 `polars_limit_price` 同口径 |
| `backend/app/services/instrument_sync.py` | 新增 `_previous_close_map`：只读 `as_of` 之前最近一个 `kline_daily` 分区；新增 `_apply_derived_price_limits`：按昨收 + 板块涨跌幅自算涨跌停价；`sync_instruments` 增加可选 `as_of` 参数 |
| `backend/tests/test_price_limits.py` | 新增 4 只漏判票的历史回归、实时路径回归、标量/向量价格一致性、非精确权威价拒绝测试 |
| `backend/tests/test_instrument_sync_limits.py` | 新建：验证维表按昨收自算、排除 `as_of` 当天分区、哨兵值保留、显式 `as_of` 生效 |

维表自算规则：

- `limit_up/limit_down = 前一交易日收盘 × 板块涨跌幅`，与行情侧 `polars_limit_price` 完全一致；
- 原 `limit_up >= 10000` 的“无涨跌幅限制”哨兵保留为 `100000.0 / None`；
- 注册制新股上市初期由 `is_no_limit_day` 判定，同样保留哨兵；
- 缺少昨收（停牌、新标的、历史不足）时置 `None`，pipeline 会自动回退理论价，不会拿脏值当权威价。

## 验证

1. 单测：`tests/test_price_limits.py` + `tests/test_instrument_sync_limits.py` 共 **30 passed**。
2. 维表同步后抽查：

```text
600392.SH 盛和资源  limit_up 15.65  limit_down 12.81  as_of 2026-12-25
002012.SZ 凯恩股份  limit_up 5.70   limit_down 4.66   as_of 2026-12-25
002882.SZ 金龙羽    limit_up 21.02  limit_down 17.20  as_of 2026-12-25
300340.SZ 科恒股份  limit_up 8.21   limit_down 5.47   as_of 2026-12-25
```

3. 删除并重算 `kline_daily_enriched/date=2026-12-25`（旧分区备份在 `tsp-data/_backup/kline_daily_enriched_date=2026-12-25_20261225-160601`），4 只票的 `consecutive_limit_ups` 均为 `1`。
4. 接口：`as_of=2026-12-25`，`counts.up=29`，4 只票均为 `status=limit_up / boards=1`。
5. 独立复算：不读维表，直接用 12-24 收盘 × 板块涨跌幅计算全市场涨停，得到 **29 只**，与接口 29 只完全一致，无多算/漏算。
6. 页面 `https://beta.lazhuzai.com/limit-ladder`：头部显示 `涨停 29`、`首板 18`；盛和资源、凯恩股份、金龙羽、科恒股份均出现在首板卡片。

## 后续注意

- 每日盘后必须先完成 `kline_daily` 同步，再跑 `sync_instruments`；否则昨收取不到，相关标的涨跌停价会置空并回退理论价。
- 补跑历史日期时可传 `sync_instruments(data_dir, as_of=date(...))`，但它仍写主 `instruments.parquet`；生产环境不要用它覆盖当前维表，测试或离线回补应使用独立 `data_dir`。
- 本次修复同时影响涨停、跌停、炸板、跌停翘板四类信号；历史上依赖旧维表价的重算结果可能变化，属于预期修正。
