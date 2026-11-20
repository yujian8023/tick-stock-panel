# 股债性价比抽屉：新增回测结论卡

## 背景

`docs/market-metrics-erp-vs-shanghai.md` 完成了 ERP 与上证指数的规律回测，但结论只存在于文档里。用户希望打开「股债性价比」指标抽屉时，能直接看到这份回测的要点，而不是只有裸数值和分位。

## 改动

`frontend/src/pages/MarketIndicators.tsx`

- 新增 `ErpBacktestNote` 组件，仅当 `metric.key === 'erp'` 时渲染；
- 位置：详情抽屉的四个 `StatBox`（冷热分位 / 近 5 年分位 / 全样本分位 / P10–P90）之后、历史曲线图之前。这样用户读完数值先看到"这些数字意味着什么"，再往下才是走势；
- 默认收起，只显示：一句话结论 + 三个 KPI（ERP ≥ 6 的一年胜率 75%、三大牛顶分位 1%/3%/6%、熊底 3/5 落在分位 ≥80）；
- 点击「展开细节」后追加：按 ERP 绝对值分档的未来 250 日上涨概率（6 格）、5 条关键发现（略贵最危险 / 底部需要耐心 / 判顶无效 / 动量确认 / 慢变量）、口径与局限说明；
- 样式沿用抽屉里「沪市核心ETF净申购」区间合计卡的写法（`rounded-btn border border-border bg-surface/70`），不引入新组件库。

## 内容口径

数值来自 `scripts/market_metrics/erp_vs_shanghai_study.py`（样本 2005-04 ~ 2026-11-20，ERP 非空 5,238 个交易日），与 `docs/market-metrics-erp-vs-shanghai.md` 一致。前端以常量 `ERP_WIN_TABLE` 硬编码，文件头注释标明来源；如果后续重跑改了口径或数据区间，需要同步脚本输出、该文档和前端常量三处。

未做的部分：没有把 ERP 分位阈值接成后端字段，也没有做成指标卡上的"底部区域 / 顶部风险"标签 —— 本轮只要求把回测说明展示在抽屉里。

## 验证

- `cd frontend && npm run build` 通过（15.4s，入口 `assets/index-Cdvcfekf.js`）；
- `docker cp dist/. tsp:/app/static/` 后 `http://localhost:3018/market-indicators` 返回 200，入口 JS 一致；
- 线上 `test.mokifans.com` 与本地容器同版本（同一入口 JS），浏览器实测：
  - 抽屉顶部数值区、四个 StatBox、回测卡、图表顺序正确；
  - 收起态高度约 132px（视口 891×837 时卡片 x=233 y=146.5 w=650），未挤压图表；
  - 展开态 6 格分档表在宽抽屉下为 6 列，窄视口回落到 3 列；5 条要点与口径段落均正常渲染；
  - 「展开细节 / 收起」切换可逆，无残留。
