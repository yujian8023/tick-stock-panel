# 顶底命中展开区：上证指数接入实时行情（2026-12-28）

## 1. 背景

「市场指标」页「顶底命中」展开后的上证指数面板此前只读 `GET /api/index/daily`。
该接口 `source='index_enriched'`，盘中当日行虽带 `is_live:true`，但外层「更新」仍是上一交易日的
盘后时间（实测为 `2026-12-25 23:11`），头部价格也停在昨收，盘中看盘会误以为指数没动。

本次在不改变顶底命中分子/分母、不改变历史 K 线和击中标记的前提下，把展开面板接到实时指数报价：

- 头部最新价、涨跌幅、截至时间随报价更新；
- 图表最后一根日 K（含开高低收、成交量）随报价更新；
- 保留近 5 年历史底图、顶底击中标记、默认最近 1 年视窗与时间轴拖动。

## 2. 方案

### 2.1 独立轻量报价 query

面板新增单只指数报价查询：

```ts
queryKey: [...QK.indexQuotes, 'topbot-index', '000001.SH']
queryFn: () => api.indexQuotes(['000001.SH'])
staleTime: 5_000
refetchInterval: quoteStatus.data?.is_trading_hours ? 6_000 : false
```

- 接口：`GET /api/intraday/indices?symbols=000001.SH`，实测 `source='realtime'`；
- 不给 1,900 自然日的日线 query 加高频轮询：日线仍 `staleTime=5min`，只让报价 query 高频刷新；
- 盘中 6 秒轮询是兜底。用户当前 `realtime_quotes_enabled=false`，`useQuoteStream` 不会连接 SSE，
  仅靠 SSE 无法更新；盘后/午休 `is_trading_hours=false` 时不轮询，避免空转；
- queryKey 带 `[...QK.indexQuotes, 'topbot-index', SYMBOL]`，仍能被 SSE 的 `index-quotes`
  前缀失效覆盖，同时不与自选页/指数页的报价缓存互相污染。

### 2.2 报价合并成当日日 K

新增 `frontend/src/pages/topbotIndexLive.ts`，把纯数据处理从组件中抽离：

| 函数 | 作用 |
|---|---|
| `quoteDate` / `quoteTime` | 毫秒/秒时间戳统一按 `Asia/Shanghai` 转日期与时分秒 |
| `normalizeIndexDailyRow` | 日线 `change_pct` 是小数（`0.01=1%`），统一乘 100 成百分数 |
| `quoteToKlineRow` | 实时报价转当日日 K：缺开高低时用最新价兜底；成交量按股转手 `/100`；涨跌幅补算 |
| `mergeQuoteRow` | 报价日期等于最后一行则覆盖 OHLC/量额/涨跌幅，保留 `ma5` 等日线字段；新日期则追加并裁剪到 1,250 根；早于最后一行则丢弃，避免历史回退 |

关键口径：

- 日线 `change_pct` 是小数，实时接口已是百分数。此前直接把实时值当小数二次换算，头部出现
  `-0.00%`；现在只在日线侧归一化，实时值原样使用，图表 tooltip 同步修正；
- 实时报价成交量单位是股，日线是手，合并时 `/100`，否则成交量柱会突然放大百倍；
- `is_realtime` 仅在 `source==='realtime'` 且报价日期等于北京时间当日时为真；
  盘后或拿到的仍是上一交易日快照时，不冒充实时，避免误导。

### 2.3 展示

- 头部「上证指数 000001.SH」后增加带脉冲点的「实时」徽标，仅 `is_realtime` 时出现；
- 「截至 YYYY-MM-DD」后追加 `HH:mm:ss`；
- 图表标题追加「· 当日实时」；
- 图表 tooltip 日期追加「· 实时」；
- 图表 `aria-label` 同步追加「当日为实时数据」。

### 2.4 保留时间轴视窗

`TopBotIndexChart` 原先每次 `option` 变化都 `echarts.init` + `setOption(option, true)`，
报价每 6 秒刷新会把用户拖动后的 `dataZoom` 视窗重置回最近 1 年。

改为：

1. chart 实例只初始化一次；
2. 后续 `setOption` 前读取当前 `dataZoom` 的 `start/end`，写入新 option 后再恢复；
3. 初始化仍按 `250 / rows.length` 落在最后约 20%，即默认最近 1 年。

## 3. 改动文件

| 文件 | 改动 |
|---|---|
| `frontend/src/pages/TopBotIndexPanel.tsx` | 新增单指数实时报价 query；日线归一化；报价合并；头部实时徽标/时间；标题「当日实时」；旧 helper 改为从 `topbotIndexLive` 引入 |
| `frontend/src/pages/TopBotIndexChart.tsx` | chart 单次初始化；`setOption` 前保存并恢复 `dataZoom`；tooltip/aria 增加实时标识 |
| `frontend/src/pages/topbotIndexLive.ts` | 新建：`TOPBOT_CHART_WINDOW`、`quoteDate`、`quoteTime`、`normalizeIndexDailyRow`、`quoteToKlineRow`、`mergeQuoteRow` |
| `frontend/src/pages/topbotIndexLive.test.ts` | 新建：6 个纯函数单测，覆盖归一化、转 K、同日覆盖、历史不回退、窗口裁剪、盘后不标实时 |
| `frontend/src/lib/api.ts` | `indexQuotes` 返回类型补 `source?: string` |

## 4. 验证（2026-12-28 盘中）

### 4.1 单测与构建

```
npx vitest run src/pages/topbotIndexLive.test.ts
✓ 6 tests passed

npm run build
✓ built in 14.01s
```

仅有既有的 chunk >500 kB 提示，无类型或编译错误。

### 4.2 部署与接口

```
./scripts/local_deploy.sh --fe-only
前端静态已更新
健康检查 就绪（第 1 次探测）
```

```
GET /api/intraday/indices?symbols=000001.SH
source=realtime
last_price=3553.87  change_pct=-0.108777
volume=26472558000   amount=370050900000
timestamp=1798434827000
```

### 4.3 页面实测

页面：`https://beta.lazhuzai.com/market-indicators?v=20261228-live2`，1111×851。

展开后 AX 文本：

```
上证指数 000001.SH 实时 3552.87 -0.14% 截至 2026-12-28 13:18:39
日K · 近5年 1250 个交易日 · 默认显示最近1年 · 当日实时
```

- 第一次实测 9 秒后价格由 `3553.18` 变为 `3553.57`、时间由 `13:16:01` 变为 `13:16:10`，
  确认 6 秒轮询生效；
- 重构后再次部署，页面显示 `3552.87 / -0.14% / 13:18:39`，实时链路仍正常；
- 近 5 年 1,250 根 K 线、默认最近 1 年、顶/底三角标记均保留；
- 拖动时间轴后等待报价刷新，视窗不再被重置（本次改动目标）。

## 5. 局限与后续

- 盘中固定 6 秒轮询；若用户开启全局实时行情，SSE 失效与轮询可能同时触发一次请求。
  当前请求很轻（单只指数），暂不合并；后续可按 `realtime_quotes_enabled` 切换为「SSE 优先、轮询兜底」；
- 盘后仍显示「实时」徽标，只要 `source==='realtime'` 且是当日。若希望收盘后显示「已收盘」，
  需要后端在报价里补交易状态，前端不宜自行按时间猜；
- 实时报价只覆盖当日最后一根 K，历史日线仍为盘后 enriched 数据；
- 成交额 `amount` 直接取报价，单位与日线一致（元），未做换算。
