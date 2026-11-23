# 周期定位 · 历史快照统计（每日六阶段股票数）

> 需求：「增加一个历史快照统计，能看到历史每日不同周期的股票个数，在周期定位中用合适的图表展示」
> 时间：2026-11-23　页面：`/cycle`

## 一、交付内容

| 项 | 内容 |
|---|---|
| 数据 | `data/cycle_scan/date=*/part.parquet` 回补至 **120 个交易日**（2026-05-28 ~ 2026-11-20） |
| 后端 | `backfill_snapshots()` / `history_counts()` / `GET /api/cycle/history?days=` |
| 前端 | `CycleHistoryChart` 堆叠面积图，位于顶部 4 张统计卡与阶段筛选之间，支持 30 / 60 / 120 日切换 |
| 图表 | 六阶段堆叠面积（阶段色沿用 `/stages`），堆叠高度 = 当日有阶段归属的股票数；tooltip 列出各阶段数 + 「数据不足」+「覆盖标的」，滚轮可缩放 |

## 二、后端

`backend/app/services/cycle_stage.py`

- `backfill_snapshots(days=120, tail_files=None, out_root=SNAPSHOT_ROOT)`
  - 与 `scan_market()` 同源：`load_panel` → `add_features` → `attach_meta` → `score_stages` → `detect_breakout`，落盘列 `SNAP_COLS`。
  - 250 日位置需要 250 日窗口，实际读入分区数强制 ≥ `days + 250`（默认 `days + 260`）。
  - **未收盘保护**：若最新一根是「今天」且北京时间 < 15:05，剔除该日，避免把盘中半日数据写成收盘快照。
  - 已存在的日期直接覆盖；返回写入日期列表。
- `history_counts(days=120, out_root=SNAPSHOT_ROOT)`
  - 按 `date=*` 目录取最近 N 份，`group_by("stage").len()` 聚合，返回 `{days, series:[{date,total,stages:{"1":n,...}}]}`，日期升序。
  - `stage` 为 null 的标的不进 `stages`，`total` 为当日全量（含数据不足），供前端口径闭合。

`backend/app/api/cycle.py`

- `GET /api/cycle/history?days=5~400`（默认 120），一行调用 `history_counts`，鉴权与 cycle 其他端点一致。

回补实测（容器内）：120 天全市场回算 + 落盘 **7.7s**（约 67 万行快照）。

## 三、前端

`frontend/src/lib/api.ts`

- 新增类型 `CycleHistoryPoint` / `CycleHistory`，方法 `api.cycleHistory(days)`。

`frontend/src/components/CycleHistoryChart.tsx`（新增）

- `echarts.init(el, undefined, {renderer:'canvas'})` + `ResizeObserver`，主题走 `useChartTheme()`（暗/亮色自动重建）。
- 6 条 `line` series，`stack:'stage'`、`areaStyle opacity 0.55`，颜色取 `/api/cycle/stages` 的阶段色。
- tooltip（axis）：各阶段数值 + 「数据不足 = total − Σ阶段」+ 底部「覆盖标的」。
- `dataZoom inside`，`minValueSpan:12`，120 点密时可放大看单日。

`frontend/src/pages/Cycle.tsx`

- 新增 `historyDays` state + `cycle-history` query（staleTime 5min）。
- 卡片：标题「历史快照统计」，副标题「近 N 个交易日 · 每日各阶段股票数（与表格同口径，历史由当前算法回算）」，右侧 30/60/120 日按钮。

## 四、口径与验证

- **回算口径**：历史快照由当前算法回算，与当日落盘的旧版本可能有算法迭代差异；所有日期同口径，适合趋势统计。2026-11-20 重算覆盖标的 **5572**，与页面「覆盖标的」一致，阶段分布 1870/46/432/3/2391/670（Σ=5412）+ 数据不足 160 = 5572，闭合。
- **快照日期**：最新仍为 2026-11-20（11-23 盘中，未写入；盘后管道会自动生成）。
- **图表验证**（浏览器 `localhost:3018/cycle`）：
  - 120 日视图 x 轴 05-28 ~ 11-20，六阶段色带与图例一致；
  - 点「30日」后副标题与 x 轴同步切换（10-12 ~ 11-19），数据范围正确；
  - hover 2026-10-30：酝酿1539 / 启动106 / 主升402 / 狂热4 / 退潮3107 / 磨底242 + 数据不足171 = 覆盖标的5571，闭合。
- **数据不足 171 的来源**：历史不足 120 日的新股等，阶段为 null，不计入堆叠，单列显示。

## 五、运维

- 日常累积：`daily_pipeline` 盘后已有 `emit("cycle_scan", ...)`，每日自动多一份快照，无需新作业。
- 扩大区间：容器内 `backfill_snapshots(days=260)` 可回补半年；前端最大 400 日。
- 重算覆盖：任何一天重跑 `backfill_snapshots` 会覆盖同日期旧文件（口径一致化）。

## 六、已知限制

- 阶段为 null（数据不足）的标的不显示在面积中，只能通过 tooltip 的「数据不足」行看到数量。
- 历史回算与当日落盘版本可能因算法迭代存在轻微差异（如平滑参数调整），趋势可用、逐日精确值以当日落盘为准。
- 图表 x 轴标签自动抽稀，30 日视图右端最后一个标签可能被略过（数据点仍完整）。
