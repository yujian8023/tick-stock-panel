# 市场指标：沪市核心 ETF 净申购「区间合计」（2026-11-19）

## 1. 需求

`/market-indicators` 的「沪市核心ETF净申购」（`etf_net_sub_yi`）新增**区间净申购合计**：金额随详情抽屉下方时间轴（ECharts dataZoom 滑块）所选区间实时累加，默认区间为**最近 3 个月**。

## 2. 口径

- 指标本身：16 只沪市核心 ETF 的当日一级市场净申购 = 份额变化 × 单位净值，单位「亿」，正为净申购、负为净赎回；仅沪市口径。序列自 2015 年（`etf_share.DEFAULT_BEG = "20150101"`），当前 2,884 个交易日。
- **区间合计 = 窗口内各交易日 `value` 直接相加**（每日增量可加，不做平均、不做复利），缺数据的交易日跳过并单独计数。
- 3 个月取 **63 个交易日**（`defaultRecentDays=63`），与 5 年默认窗口（1,250 交易日）互不影响：只有该指标抽屉的默认窗口变成 3 个月，其余指标仍按 5 年。

## 3. 实现

只改前端 `frontend/src/pages/MarketIndicators.tsx`，不改后端、不新增接口（抽屉里 `api.marketMetricsSeries(key)` 一次已取回全序列，求和在前端完成）。

| 位置 | 改动 |
|---|---|
| `SeriesChart` 新增 props | `onRangeSum?: (info) => void`、`defaultRecentDays?: number`（默认 1250，保持向后兼容） |
| `SeriesChart` 默认窗口 | `zoomStart = Math.max(0, xs.length - defaultRecentDays)`，净申购传 63 → 最近 3 个月 |
| `SeriesChart` 新增 effect | 订阅 ECharts `dataZoom` 事件（位置在 `setOption` 之后），每次从 `getOption().dataZoom[0]` 读 `startValue/endValue`（只有百分比时按比例折算），对 `[s, e]` 区间求和后回调；挂载时立即执行一次，保证首屏有值 |
| `MetricDrawer` | `isNetSub = metric.key === 'etf_net_sub_yi'`；新增 `rangeSum` state 与横幅「区间净申购合计 · 起止日期 · N 个交易日 · ±X 亿」；净申购为红（`#e11d48`），净赎回为蓝（`#0284c7`） |
| 抽屉底部说明 | 该指标改写为「默认展示最近 3 个月」，其他指标仍为「最近 5 年」 |

取值链路：`dataZoom` 区间索引 → `rows[i].date/value` → 求和 → 横幅。区间用的就是图表当前可见窗口，所以图表与数字永远口径一致。

## 4. 实测（2026-11-19）

- 页面默认状态：`2026-08-14 → 2026-11-18 · 63 个交易日`，合计 **+3167 亿**（红色）
- 独立复核：`GET /api/market-metrics/series?metric=etf_net_sub_yi` 返回 2,884 条，取 `2026-08-14 ~ 2026-11-18`（末 63 条）逐日求和 = **3167.0 亿**，与页面一致
- 首屏数字来自与拖动同一段求和逻辑（挂载即执行一次），说明区间读取与累加链路实际跑通

## 5. 后续可选

- 若想让其他 flow 类指标也支持区间合计，可把 `isNetSub` 换成指标元数据里的字段（如 `aggregate: "sum"`），由后端 `market_metrics.py` 下发，避免前端硬编码 key。
- 「沪市核心ETF净申购5日」（`etf_net_sub_5d`）是滚动 5 日口径，区间直接求和会重复计算，**不适合**套用该展示。
