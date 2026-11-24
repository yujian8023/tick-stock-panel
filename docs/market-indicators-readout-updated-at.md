# 共振读数 / 顶底命中 增加「更新时间」（2026-11-24）

## 背景

「逃顶抄底共振读数」和「顶底命中」都是从全市场指标宽表里即时算出来的汇总读数，
但页面上没有任何时间锚点：盘中刷新、盘后同步之后数值会变，用户无法判断眼前这组读数
是哪一刻的数据。逐指标卡片已有各自的 `as_of`（见 `market-indicators-per-metric-as-of.md`），
这两个汇总读数反而缺时间。

## 改动

### 后端 `backend/app/services/market_metrics.py`

- 新增 `_updated_at(data_dir)`：取 `market_metrics/market_metrics.parquet` 的**文件写入时刻**，
  格式 `YYYY-MM-DD HH:MM`（本地时间）；
- `build_overview()` 返回体新增 `updated_at`（空数据集分支同样带出）。

取文件 mtime 而不是「当前时间」的理由：它记录的是这份宽表**真正被写盘的时刻**，
盘后同步完成即更新，与读数内容一一对应；用请求时间会把「刚刷新过」误标成「刚更新」。

### 前端

- `api.ts`：`MarketMetricsOverview` 增加 `updated_at?: string | null`；
- `MarketIndicators.tsx`：`ReadoutStrip` 增加 `updatedAt` 入参，卡片右侧（`ml-auto`）显示
  `Clock 更新 2026-11-24 15:46`；
- `TopBotHitStrip.tsx`：同样接收 `updatedAt`，右侧同一位置显示，与上方读数卡对齐。

位置选择：两卡都是横向信息条，说明文字在右、数值在左；把时间放在最右端、与其上方的
说明文字同一基线，既不打散读数区，也能让两张卡的时间标签垂直对齐。

## 实测（2026-11-24）

```
GET /api/market-metrics/overview
as_of       2026-11-24
updated_at  2026-11-24 15:46
readout     {heat: 32, cold: 68, level: neutral, signal: 中性, count: 8}
```

页面：共振读数卡右上「更新 2026-11-24 15:46」，顶底命中卡右上同值；当日读数 中性（热 32 / 冷 68），
熊底击中 4/6、牛顶击中 0/9。

## 局限

- mtime 反映的是宽表整体写入时间，不区分「哪些指标是今天新增、哪些是沿用旧值」——
  单指标的日期差异仍以各卡片/抽屉的 `as_of` 为准；
- 若运维直接改文件内容而不触发写盘（极少数场景），mtime 会滞后，届时应以 `as_of` 与数据核对。
