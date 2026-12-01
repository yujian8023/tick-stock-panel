# 回测成本口径（P0-3）

> 状态：2026-12-01 完成。目标口径 `minFee=5` / 印花 0.05% / 过户费 0.001% / 滑点 0.05%，回测、模拟盘、API、前端四处同口径。

## 1. 为什么必须先做这一项

高频做 T 策略单笔金额小、换手高，成本差一个量级就能把负期望的回测结果"洗"成正收益。改造前实际存在的偏差：

| 项目 | 目标口径 | 改造前（回测 engine） | 改造前（模拟盘 paper） |
|---|---|---|---|
| 佣金 | 万2，**每笔最低 5 元** | 0.0002 可调，**无最低 5 元** | 0.00025，有最低 5 元 |
| 印花税 | 0.05%（0.0005），仅卖出 | `stamp_tax_pct=None` → 0；前端默认 1‰ = 0.1% | 默认 0.001（0.1%） |
| 过户费 | 0.001%（0.00001），双边 | **完全没有** | **完全没有** |
| 滑点 | 0.05%（5 bps），双边 | ✓ 5.0 bps | ✓ 5.0 bps |

`strategy/paper.py` 的注释当时写着"费用默认值 — 与回测 engine.py 一致"，但 `MIN_COMMISSION` 只存在于模拟盘，回测没有——文案与实现不符，这次一并修正。

## 2. 现在的口径（唯一事实来源：`backtest/engine.py` 的 `MatcherConfig`）

```python
commission_pct   = 0.0002    # 万2，可由 commission_pct / fees_pct 覆盖
min_commission   = 5.0       # 每笔佣金下限（元）
stamp_tax_pct    = 0.0005    # 印花税 0.05%，仅卖出；显式传 None 视为关闭
transfer_fee_pct = 0.00001   # 过户费 0.001%，买入卖出双边
slippage_bps     = 5.0       # 滑点 0.05%，双边
```

**资产类型差异**：ETF 免印花税、免过户费（A 股基金交易实际不收），引擎按 `asset_type="etf"` 自动归零；股票按上表收取。模拟盘 `buy_fee`/`sell_fee` 同样按订单的 `asset_type` 分支。

单笔金额口径（不再用比例近似记账）：

- 买入总额 `entry_value(price, qty)` = `qty*price*(1+滑点) + max(买入额*commission_pct, min_commission) + 买入额*transfer_fee_pct`
- 卖出净额 `exit_value(price, qty)` = `qty*price*(1-滑点) - max(卖出额*commission_pct, min_commission) - 卖出额*stamp_tax_pct - 卖出额*transfer_fee_pct`
- 份额反推 `max_shares_for(cash, price)` 保留 `buy_cost_pct()` 比例近似（仅用于"这笔钱最多能买多少股"，误差在 1 个 100 股整手内，不影响成交价与记账）。

自检数值（容器内实测）：

- 1000 股 @10 元买入：`entry_value = 10010.1`（10005 成交额 + 5 佣金 + 0.1 过户费）
- 1000 股 @10 元卖出：`exit_value = 9984.9`（9995 成交额 − 5 佣金 − 4.9975 印花 − 0.09995 过户费）
- `commission_amount(1000 元)` = 5.0（0.2 元佣金被 5 元下限托底）

## 3. 改动清单

**后端 `backtest/engine.py`**
- `MatcherConfig` 新增 `min_commission`、`transfer_fee_pct`；`stamp_tax_pct` 默认由 `None` 改为 `0.0005`。
- 新增 `commission_amount` / `buy_cost` / `sell_cost` / `entry_value` / `exit_value` / `max_shares_for`。
- 5 处记账点全部改为金额口径：matrix 独立、panel 独立、panel 组合卖出（2 处）、matrix 组合建仓、panel 组合建仓。单票百分比模式按"100 股名义额"折算费用。
- 8 处 `buy_cost_pct` 局部变量删除，仅保留方法定义供份额反推。

**后端 `backtest/strategy.py`**
- `StrategyBacktestConfig` 加 `min_commission`、`transfer_fee_pct`，`stamp_tax_pct` 默认 0.0005。
- 两处 `MatcherConfig(...)` 透传；结果序列化 dict 加两键（前端"从结果恢复参数"能读回）。

**后端 `api/backtest.py`**
- `StrategyBacktestRequest`、`GET /strategy/stream` 的 query 参数加 `min_commission` / `transfer_fee_pct`，`stamp_tax_pct` 默认 0.0005。
- `_make_job_key` 参数与 raw 串加入两个字段（否则"改了最低佣金却命中旧缓存"）。
- `POST /strategy/run` 与 `stream` 的 cfg 构造均透传；cancel 端点按 query 解析，缺省与 stream 侧一致（5 / 0.00001）。
- `optimize/stream`、`walkforward/stream` 的 `stamp_tax_pct` 默认统一为 0.0005（与回测一致）；最低佣金/过户费走 Config 默认值。

**后端 `strategy/paper.py`**
- `DEFAULT_COMMISSION_PCT` 0.00025 → 0.0002，`DEFAULT_STAMP_TAX_PCT` 0.001 → 0.0005，新增 `DEFAULT_TRANSFER_FEE_PCT = 0.00001`。
- `buy_fee` / `sell_fee` 计入过户费（默认取 `DEFAULT_TRANSFER_FEE_PCT`）。
- 注意：改的是**默认值**，只影响新建账户；存量账户已把费率写进账户配置，不追溯重算历史成交。

**前端 `StrategyBacktest.tsx` + `lib/backtestTask.ts` + `lib/storage.ts`**
- 印花税默认 `'1'` → `'0.5'`（0.5‰ = 0.05%）。
- 新增「佣金最低(元)」「过户费 ‰」两个输入（默认 5 / 0.01），随参数保存、恢复、进 query。
- 单位换算：佣金 ‱/10000、印花 ‰/1000、过户费 ‰/100000、滑点直接 bps。

## 4. 验证

- 容器内 import + 数值自检：`entry_value` / `exit_value` / `paper.buy_fee` / `paper.sell_fee` 与手算一致（见第 2 节）。
- 同策略同区间 A/B（`boll_breakout`，2026-09-01 → 2026-11-28，5 仓，100 万本金）：

| 口径 | total_return | max_drawdown |
|---|---|---|
| 旧（印花 0、无最低佣金、无过户费） | -18.91% | -34.10% |
| 新（0.05% + 5 元下限 + 0.001%） | **-19.43%** | **-34.45%** |

差 −0.52pp 收益、−0.35pp 回撤。3 个月 5 仓的中频策略成本影响有限，但这正是"做 T 高频"会放大到量级的同一处误差。

- 线上端到端（`beta.lazhuzai.com/backtest`，布林突破，2026-09-01 → 2026-12-01，10 仓、131 笔，页面「佣金最低(元)」5 → 20）：

| 最低佣金 | 总收益 | 最终权益 | 总耗时 |
|---|---|---|---|
| 5 元 | -29.95% | 700,532.20 | 3.0s |
| 20 元 | -30.07% | 699,270.39 | 2.7s |

差 −1,262 元（−0.12pp）——只有小额成交笔受下限影响，说明下限真正按"每笔"生效，且改了参数不会命中旧缓存结果。

## 5. 资产类型与单票模式（2026-12-01 补充）

**ETF**：`asset_type="etf"` 时 `stamp_tax_pct` 与 `transfer_fee_pct` 在成本计算中归零（`_stamp_pct()` / `_transfer_pct()`）。自检：1 万股 @10 元卖出，股票成本 15.1 元（佣金 5 + 印花 5 + 过户 0.1 + 滑点 5），ETF 为 10.0 元（佣金 5 + 滑点 5）；回收资金 9984.9 vs 9990.0。

**单票模式**（`simulate()` 的逐票百分比记账）：改用固定名义仓位 `SINGLE_SYMBOL_NOTIONAL = 100_000`（取 `min(10万, initial_capital)`），卖出额按同一份额基数随价格缩放。原"100 股一手"折算会把 5 元下限摊成 0.25%~1%：同一笔 10 元买、12 元卖，旧口径费率 1.17%，新口径 0.22%，**虚高 5.4 倍**。10 万接近 A 股短线/做 T 单笔常见规模。

## 6. 未覆盖与已知取舍

1. **挖掘/优化链路**（`mining.py`、`mining_runtime.py`）仍以 `fees_pct` 单比例近似记账，未接最低佣金与过户费。挖矿工作台「成本」摘要已标注"比例近似，未计每笔最低佣金与过户费"。挖矿输出用于候选**相对排序**，绝对收益不作决策依据；待 P1-1 用挖矿候选做绝对收益比较时再接。
2. **存量回测结果**：印花默认从 0 变 0.05% 会改变历史配置的复算结果。结果是按参数缓存/持久化的，旧记录不自动重算；用户"从结果恢复参数"会带回当时的参数。
3. 模拟盘存量账户的费率写死在账户配置里，改默认值只影响新建账户，不追溯重算历史成交。
