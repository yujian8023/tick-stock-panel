# 市场指标 27 → 19：下架与合并记录（2026-12-06）

## 1. 结论

按「顶底识别力 + 相关性 + 跨页重复」三条标准，市场指标页从 **27 张卡压到 19 张**：

| 分类 | 原数量 | 现数量 | 变化 |
|---|---:|---:|---|
| 逃顶抄底 | 8 | 6 | 删 `up_ratio`、`seal_rate` |
| 风格轮动 | 3 | 3 | 不变 |
| 波动率与趋势 | 5 | 4 | `vol60` 并入 `vol20` |
| 资金与流动性 | 8 | 4 | 删 `avg_turnover`；`etf_amount_yi`、`etf_breadth` 并入 `etf_ratio20`；`etf_net_sub_yi` 并入 `etf_net_sub_5d` |
| 行业拥挤度 | 3 | 2 | 删 `ind_switch_20` |
| **合计** | **27** | **19** | **-8** |

数据列仍保留在 `market_metrics.parquet`，管道不用回补；只是不再单独占卡。副指标以一行小字挂在主卡上，详情抽屉仍可看主指标历史。

## 2. 下架的 4 个（不再展示）

| 指标 | 顶/底命中 | 依据 |
|---|---|---|
| 涨跌家数比 `up_ratio` | 0/5、0/5 | 与情绪综合分 ρ=**0.92**；同为宽度指标，`above_ma20_pct` 顶底 **5/5、5/5** 且能提前 60 日预警，`up_ratio` 无独立信息 |
| 封板率 `seal_rate` | 0/5、0/5 | 连板梯队页已展示同值同分位（12-04：58.2%、分位 13%），跨页重复；且它服务打板情绪，不是大盘顶底 |
| 个股平均成交额 `avg_turnover` | 4/5、0/5 | 与全 A 成交额 ρ=0.93（20 日变化 **0.98**），等于成交额除以股票数，同源重复 |
| 20 日领涨切换次数 `ind_switch_20` | 0/5、0/5 | 无 lift、无预警能力；行业第一切换受分类口径影响大，读数难落到动作 |

## 3. 合并的 4 个（保留读数，不单独占卡）

| 原卡片 | 并入 | 卡面呈现 | 依据 |
|---|---|---|---|
| 60 日年化波动 `vol60` | 20 日年化波动 `vol20` | `60日 15.5%` | ρ=**0.866**，两者顶底都判不出；20 日更灵敏，60 日做平滑参照 |
| 核心 ETF 成交额 `etf_amount_yi` | ETF 量能倍数 `etf_ratio20` | `成交额 879亿` | 原始成交额有规模漂移，倍数才可比；绝对值仍保留在卡面 |
| ETF 放量广度 `etf_breadth` | ETF 量能倍数 `etf_ratio20` | `广度 30%` | 广度就是「倍数 ≥1.5 的占比」，与倍数 ρ=0.86，同一条数据的两种切法 |
| 沪市核心 ETF 净申购（单日）`etf_net_sub_yi` | 净申购 5 日 `etf_net_sub_5d` | `当日 +143亿` | 5 日累计已给方向，单日只做当日脉冲；两张卡看同一序列浪费版面 |

## 4. 保留但降权的判断

- `vol20` 顶底判不出，但它是仓位/风控的基准刻度，保留为主卡。
- `ma250_dev` 与 `dd250` 相关性 0.80，但一个测「离均线多远」、一个测「离高点回撤多深」，顶底命中互补，保留两张。
- 风格三比值（`div_growth`、`large_small`、`value_growth`）彼此相关度不足 0.8，是三个不同轴；样本只够 2–3 组顶底，**它们不用于择时，用于风格观察**，保留。
- ETF 与风格共 7 个指标属于「样本不足」而非「判不出」，后续有更多顶底样本再决定去留。

## 5. 实现

- `backend/app/services/market_metrics.py`
  - `METRICS` 从 27 项减到 19 项；分类文案同步（资金去掉「换手」、拥挤度去掉「轮动」）。
  - 新增 `extras` 元数据与 `_extra_text()`：主卡返回 `extras: [{label, text}]`，取该列最新有效值并按 digits/unit/signed 格式化。
  - 已下架列仍留在宽表中；`build_overview` 只遍历 `METRICS`，不再输出独立卡。
  - `READOUT_KEYS` 随 `METRICS` 自动从 8 项降到 6 项。
- `frontend/src/lib/api.ts`：`MarketMetricItem` 增加可选 `extras`。
- `frontend/src/pages/MarketIndicators.tsx`：主数值下渲染一行副指标（10px，`60日 15.5%` / `成交额 879亿 广度 30%` / `当日 +143亿`）。
- `frontend/src/pages/TopBotHitStrip.tsx`：顶底命中的分母改为「只统计当前仍在页面上的指标」，避免已下架指标留在静态 `SIGNAL_TRIGGERS` 里虚增分母。

## 6. 验证（12-04 数据）

- 接口 `build_overview`：分类计数 `trap 6 / style 3 / trend 4 / flow 4 / crowd 2`，合计 **19**。
- 副指标输出：
  - `vol20` → `60日 15.5%`
  - `etf_ratio20` → `成交额 879亿`、`广度 30%`
  - `etf_net_sub_5d` → `当日 +143亿`
- 页面实测：5 个 section 分别为 6/3/4/4/2 张卡，合计 19；无空分类、无控制台报错。
- 顶底命中分母：牛顶 **9 → 8**（`avg_turnover` 的 top 档不再计入），熊底维持 **6**；当前命中仍为 1/8 与 1/6。
- 共鸣读数：12-04 仍为「偏冷」，热 18 / 冷 82，合成项 **8 → 6**。

## 7. 回滚

```bash
git revert <本次提交 sha>
# 后端：docker cp backend/app/services/market_metrics.py tsp:/app/app/services/market_metrics.py && docker restart tsp
# 前端：cd frontend && npm run build && docker cp dist/. tsp:/app/static/
```

数据宽表未改动，回滚只涉及代码与展示，不需要重跑管道。
