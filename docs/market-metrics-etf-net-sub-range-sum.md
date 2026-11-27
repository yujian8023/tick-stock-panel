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

## 5. 顺带修复：抽屉遮罩顶部漏白

现象：详情抽屉打开后，遮罩顶边距页面顶端还差一点，上面露出 16px 页面内容。

根因：抽屉根元素是 `fixed inset-0`，但它同时是页面容器 `<div class="mx-auto max-w-[1440px] space-y-4 px-4 py-5">` 的最后一个子元素。Tailwind 的 `space-y-4` 规则 `.space-y-4 > :not([hidden]) ~ :not([hidden]) { margin-top: 1rem }` 命中了它，实测 `getComputedStyle` 为 `margin: 16px 0 0`，于是 `fixed` 元素整体下移 16px，遮罩只覆盖 `height - 16`。

修复：抽屉根加 `!mt-0`（`margin-top: 0 !important`，优先级高于 space-y 的普通双类规则），不改父容器、不影响其他区块间距。

实测（浏览器内读取）：修复前 `rect.top = 16, height = 821`（视口 837）；修复后 `rect.top = 0, height = 837, margin = 0px`，面板 `left=210 / width=768` 不变，系统截图确认遮罩已铺满顶端。

> 曾尝试把抽屉 `createPortal` 到 `document.body` 以彻底脱离页面容器，但该环境下面板内容渲染异常（header 与 ECharts 画布空白），已回退，最终采用 `!mt-0` 的最小改动。

## 6. 后续可选

- 若想让其他 flow 类指标也支持区间合计，可把 `isNetSub` 换成指标元数据里的字段（如 `aggregate: "sum"`），由后端 `market_metrics.py` 下发，避免前端硬编码 key。
- 「沪市核心ETF净申购5日」（`etf_net_sub_5d`）是滚动 5 日口径，区间直接求和会重复计算，**不适合**套用该展示。

## 当日补算 job（2026-11-27）

`etf_net_sub_yi` 的数据链是「上交所份额日差 × 净值」，份额源为 `query.sse.com.cn`
的 ETF 份额披露接口（`COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L`）。
交易所的 T 日份额要 T 日晚间才出（ETF 之家标注总规模每交易日 23:00 更新；
实测 15:35 取不到当日、23:37 可取到），而盘后管道默认 15:35 跑
`etf_share.sync_shares(days=10)`，因此宽表这一列长期滞后一个交易日。

新增独立 job `etf_net_sub_late`（工作日 23:10，Asia/Shanghai）：只做
`etf_share.sync_shares(days=10)` + `sync_nav_if_stale` + `market_metrics_sync.rebuild`，
不触碰主管道与日K；`misfire_grace_time=3600`。

必须调 `rebuild` 而不是 `sync_after_pipeline`：后者按「宽表日期 ≥ regime 日期 且
mtime 不落后」判断会直接跳过，晚间补份额后 regime 没变，重算会被吞掉。

验证（2026-11-27 手动执行）：份额 as_of 11-27（新增 160 行）、净值 as_of 11-27、
宽表重算至 11-27，`etf_net_sub_yi = 230.58 亿`（5 日 625.22 亿，分位 43.75%）。
