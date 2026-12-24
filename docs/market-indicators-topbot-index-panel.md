# 顶底命中条「上证指数」日 K 与历史击中标记（2026-12-24）

## 1. 背景与定位

「市场指标」页的「顶底命中」只回答一件事：当前有多少个**可判顶底**的指标落在极端档。
上证指数不能作为第 10 个指标加入其中的 x/y：

- 顶底标签本身由 `sh_close` 的 ZigZag 定义，指数不能预测自己的顶底；
- `dd250`、`ma250_dev` 已经是上证派生指标，再叠一个指数会造成重复计数；
- 一旦改变分母，此前所有顶底命中的历史口径都不可比。

因此本次做的是**旁路展示**，不是新增命中指标：在顶底命中卡右侧加一个「上证指数」按钮，
点开后在同一张卡内展开上证**近 250 个交易日日 K**，并在 K 线上标出历史顶底击中峰值。
顶底命中的分子、分母与当前读数完全不变。

## 2. 交互与展示

- 按钮位于卡片首行右侧，与 `updatedAt` 同组；收起时文案「上证指数」，展开时「收起」，
  chevron 同步旋转；
- 折叠态分两行：首行左侧是「顶底命中」+ 口径提示图标，右侧是更新时间与展开按钮；
  次行是熊底 / 牛顶两个命中块，各为「标签 + 分子/分母 + 分段命中条」，中间用竖线分隔；
- 原来常驻的长口径文案收进「顶底命中」旁的 ⓘ 悬浮提示，避免把统计块挤散；
- 按钮带 `aria-expanded` 与 `aria-controls="topbot-index-panel"`，展开区挂在卡片内部、
  命中行下方，用 `border-t` 分隔；
- 面板顶部：最新收盘、涨跌幅、数据截至日期；右上角仅保留「拖动底部时间轴缩放」提示，
  不再提供「打开指数页」入口；
- 四个统计位：250 日收盘高、250 日收盘低、年线 MA250、区间首尾；
- 中部为 ECharts 日 K：主图蜡烛（红涨绿跌）+ 下方成交量柱；250 个交易日一屏展示；
- K 线下方的 ECharts 时间轴支持拖动两端手柄缩放区间、拖动选中段平移，鼠标滚轮也可缩放；
- K 线上叠加顶/底击中三角标记：红色向上三角标在当日最高价上方，蓝色向下三角标在最低价下方，
  标签为「顶N」/「底N」，N 为当日命中的指标个数；
- 图例注明「同侧 ≥2 个指标」；底部注明三角为连续击中区间的峰值日、不是买卖信号；
- tooltip 显示当日开/高/低/收、涨跌幅，以及该日命中的指标名称；
- 加载中显示「加载上证指数…」，失败显示「上证指数暂不可用」并提供重试；
  历史命中接口失败时 K 线仍正常显示，仅提示「击中标记暂不可用，重试」。

## 3. 数据口径

### 3.1 日 K

- 接口：`GET /api/index/daily?symbol=000001.SH&days=500`；
- `days` 是**自然日**，不是交易日：500 个自然日实际返回约 334 个交易日；
- 前端按日期升序、过滤有效收盘价后 `slice(-250)`，展示与统计都使用最近 250 个交易日；
- 250 日高/低、MA250 全部使用**收盘价**，与「距250日高点回撤」卡片保持同一口径；
  因此标签写作「250日收盘高/低」，避免与 K 线盘中最值混淆；
- 实测 2026-12-24：250 日收盘高 4242.57、距高 -15.53%，与卡片 -15.5% 一致；
- 涨跌幅优先取接口的 `change_pct`，缺失时用前收计算；
- 图表 `dataZoom` 同时绑定主图与成交量两条 x 轴：底部 slider 可拖手柄缩放、拖动选中段平移，
  `inside` 支持鼠标滚轮缩放；初始为全部 250 日，最小保留 20 个交易日；
- React Query key：`QK.indexDailyLast('000001.SH', 500)`，与指数页按起止日期的
  `indexDaily` 缓存区分，同时仍能被 `['index-daily']` 的失效逻辑覆盖。

### 3.2 历史击中

- 新接口：`GET /api/market-metrics/topbot-history?days=250`；
- 返回 `{as_of, days, rows:[{date, pcts, variants}]}`：
  - `pcts`：每个指标截至当日的 5 年滚动分位，窗口为最近 1,250 个有效值、最少 120 个样本，
    与概览 `pct_roll` 同口径；
  - `variants`：成交额年量能、ETF 净申购占规模等分项原始值；
- 前端不复制阈值，而是复用 `marketSignalTriggers.ts` 的同一套档位：
  `inBand` 为闭开区间，最高档 `[95,100]` 包含 100；
- 只统计当前页面实际展示的指标（`metrics` 的 key），避免把已下架指标算进命中；
- 分项指标按 `source` 取对应原始值（如全 A 成交额用 `amount_ratio250`），其余取 `pct_roll`；
- **事件压缩**：同一侧连续命中的交易日合并为一段，只取命中数最多的峰值日；
  峰值命中数 ≥2 才画标记，避免单指标噪声把 250 根 K 线糊满；
- 标记按日期匹配 K 线，找不到对应交易日的标记跳过。

## 4. 改动文件

| 文件 | 改动 |
|---|---|
| `backend/app/services/market_metrics.py` | 新增 `build_topbot_history`，逐日计算 `pcts` 与 `variants` |
| `backend/app/api/market_metrics.py` | 新增 `GET /api/market-metrics/topbot-history`，`days` 限制 30–1250 |
| `frontend/src/pages/topbotHits.ts` | 新建：共享 `inBand`、`hitKeysForSide`、`buildHitMarkers`（连续区间峰值压缩） |
| `frontend/src/pages/TopBotIndexChart.tsx` | 新建：ECharts 日 K + 成交量 + `markPoint` 顶底标记 + tooltip |
| `frontend/src/pages/TopBotIndexPanel.tsx` | 由 SVG 收盘折线改为日 K；接历史命中接口；统计位改为「250日收盘高/低」 |
| `frontend/src/pages/TopBotHitStrip.tsx` | 折叠态重排为「标题行 + 双命中块」；口径文案收进提示；把 `metrics` 传入展开面板；`inBand` 改为从 `topbotHits` 引入 |
| `frontend/src/lib/api.ts` | 新增 `MarketTopBotHistory` 类型与 `marketMetricsTopbotHistory` |
| `frontend/src/lib/queryKeys.ts` | 新增 `topbotHistory(days)` |

## 5. 实测（2026-12-24）

构建：

- `cd frontend && npm run build` 通过；
- 市场指标 chunk `MarketIndicators-0ICbrlYA.js`，入口 `index-BX0F2hAP.js`；
- `docker cp backend/app/... tsp:/app/app/...` 后 `docker restart tsp`；
- `docker cp frontend/dist/. tsp:/app/static/`。

接口：

```
GET /api/market-metrics/topbot-history?days=250
status 200
as_of 2026-12-24
days 250
rows 250
first.date 2025-12-15
last.date  2026-12-24
last.pcts.ma250_dev 7
last.pcts.dd250 8
last.pcts.amount_yi 60
last.variants.amount_ratio250 0.52
```

页面（`https://beta.lazhuzai.com/market-indicators?v=20261224-strip2`，1111×851）：

```
上证指数        3583.72   +0.00%   截至 2026-12-24
250日收盘高     4242.57   距高 -15.53%
250日收盘低     3476.47   距低 +3.09%
年线 MA250      3931.05   偏离 -8.84%
区间            25-12-15 ~ 26-12-24   近 250 个交易日
日K             近 250 个交易日
```

K 线、成交量、顶/底三角标记均正常渲染；近 250 日按「同侧连续区间峰值 ≥2 个指标」压缩后
约 7 个标记。折叠态下标题行不再溢出口径长文，熊底 / 牛顶两块左右分离，竖线分隔；
顶底命中保持：熊底 3/8、牛顶 0/7；展开/收起、时间轴缩放、加载失败重试均正常；
面板右上角已不再出现「打开指数页」，只保留时间轴提示。

时间轴拖动实测：把左端手柄从 2025-12-15 拖到 2026-04 附近后，K 线、成交量与击中标记同步
收窄到约 2026-04-23 ~ 2026-12-18，说明 `dataZoom` 已同时作用于主图与成交量；刷新页面可恢复全区间。

## 6. 局限与后续

- 标记采用「连续区间峰值日 + 同侧 ≥2 个指标」的压缩口径，不是全部命中日；
  该阈值是当前可读性选择，若要看单指标命中可后续加开关；
- 250 日高/低仍是收盘口径，未改成盘中最高/最低；
- 默认展示最近 250 个交易日；时间轴可缩放和平移，最小保留 20 个交易日；
  窄屏下默认蜡烛仍较密，可拖时间轴查看局部；
- 面板是旁路信息，不进入顶底命中的分子/分母；
- 若后续要把指数纳入命中统计，需要先解决重复计数与口径统一，不能直接加第 10 个指标；
- 移动端未单独验收，窄屏下按钮会随右侧组换行，统计位为两列。
