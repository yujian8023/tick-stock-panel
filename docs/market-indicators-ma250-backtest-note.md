# 距MA250偏离抽屉：新增回测结论卡

## 背景

`docs/market-metrics-backtest-batch1.md` 完成了首批三个指标的回测，其中「距MA250偏离」是唯一顶底双向判别清晰的指标（牛顶分位 96%/100%/81%，熊底 1%/0%/8%）。用户要求把它做进抽屉，形态与「股债性价比」的回测卡保持一致。

## 改动

`frontend/src/pages/MarketIndicators.tsx`

- 新增 `MA250_BANDS` 常量与 `Ma250DevBacktestNote` 组件，仅当 `metric.key === 'ma250_dev'` 时渲染；
- 位置：与 `ErpBacktestNote` 相同 —— 四个 `StatBox` 之后、历史曲线图之前，即 `isNetSub` 区间卡与 `SeriesChart` 之间；
- 默认收起：一句话结论（能双向标出顶底位置、但不能给精确时点）+ 三个 KPI（分位 ≤20 一年胜率 77%、三大牛顶分位 96%/100%/81%、三大熊底 1%/0%/8%）；
- 展开后追加：5 档分位表（0–20 / 20–40 / 40–60 / 60–80 / 80–100，每格显示一年均值与胜率）、5 条发现、口径与局限；
- 样式完全沿用 `ErpBacktestNote`（`mx-2 mt-3 rounded-btn border border-border bg-surface/70 px-3 py-2`），未引入新组件。

与 ERP 卡的两处差异：

1. 分档表 5 格（ERP 是 6 格绝对值区间），每格把「胜率」二字显式写出。第一版只写了裸数字 77%，截图里无法分辨是胜率还是均值，已修正；
2. 头部样本数写「上证 4,816 个交易日」，即 `ma250_dev` 分位可算的样本数，不是非空行数（5,065）。

## 内容口径

数值来自 `scripts/market_metrics/backtest_engine.py` 跑 `ma250_dev` 的结果，样本 2006-01-13 ~ 2026-11-20，分位可算 4,816 个交易日，与 `docs/market-metrics-backtest-batch1.md` 第 2 节一致。

前端以 `MA250_BANDS` 常量硬编码。**如果后续重跑改了窗口、前瞻周期或数据区间，需要同步三处**：引擎输出、`market-metrics-backtest-batch1.md`、前端常量与文案。

口径说明写进了卡片末尾：分位取 1,250 日滚动百分位（最少 250 日）；前瞻收益以上证收盘计，不含分红与成本；逐日观测重叠，胜率不等同独立样本概率；ZigZag 30% 下独立顶底仅 10 组，不能外推到更短周期。

## 叠加上证综指（2026-11-21 补充）

`ma250_dev` 原本按 `docs/market-metrics-overlay-sh-close.md` 的判据**不加** overlay：它本身就是 `(sh_close / MA250 − 1) × 100`，与上证日变化相关 0.96，叠加信息增量低。

用户提出「指标中没有添加上证综指数据吗」后加入，只改后端指标定义：

```python
"overlay": "sh_close", "overlay_name": "上证综指"
```

前端无需改动 —— `SeriesChart` 已通用支持右轴 overlay（`yAxisIndex: 1`）+ 图例 + 底部「橙色线为上证综指（右轴）」说明。接口 `GET /api/market-metrics/series?metric=ma250_dev` 现返回 `overlay.name=上证综指`、`overlay.rows=5065`，最新值 3533.79。

取舍已记入 overlay 文档 3.2b 节：看具体点位更直观，但两线同形、交叉点无数学含义；`ma60_dev` / `dd250` 仍不加。

## 未做的部分

- 没有新增后端字段或接口，分位阈值仍是前端常量；
- 没有给指标卡加「顶 / 底」标签（例如卡片上直接标「低位区」），本轮只做抽屉内说明；
- 没有把「位置 × 量能」交叉检验结果做进去，留待下一批。

## 验证

- `cd frontend && npm run build` 通过（14.72s），页面 chunk `assets/MarketIndicators-C84eQBkx.js`，入口 `assets/index-DTEd0utI.js`；
- `docker cp dist/. tsp:/app/static/` 后：容器内 chunk 含新文案，`localhost:3018/market-indicators` 与 `test.mokifans.com/market-indicators` 引用的入口 JS 一致；
- 浏览器实测（891×837 视口）：
  - 点击「距MA250偏离」卡片，抽屉内顺序为 标题数值 → 四个 StatBox → 回测卡 → 曲线，正确；
  - 收起态：一句话结论 + 三个 KPI 正常渲染；
  - 展开态：5 格分档表为 5 列（`sm:grid-cols-5`，窄屏回落 2 列），每格「均值 +9.9% / 胜率 77%」同行不换行，`grid.scrollWidth 890 ≤ clientWidth 891`，无横向溢出；
  - 「展开细节 / 收起」切换可逆：收起后分档表与 5 条发现消失，KPI 保留；
  - 回归：重新打开「股债性价比」抽屉，`回测结论` 与 `ERP ≥ 6 一年后胜率 75%` 仍在，ERP 卡未被影响。

效果图：`docs/assets/market-indicators-ma250-backtest.png`（展开态）。
