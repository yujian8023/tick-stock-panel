# AI 助手 P1-B：模拟盘组合与「持仓 × 策略」重合

## 1. 这轮解决什么

P1-A 把可转债菜单接进助手后，P1-B 要解决两个跨菜单问题：

1. 用户在模拟盘页问「我的账户现在什么状态」，助手不能只答「去页面看」，要能直接读到账户、持仓、权重、集中度和回合统计。
2. 用户在上层问「我的持仓和新策略重合多少」，助手不能先跑策略再自己口算代码交集，要用一个受控工具一次算清：重合名单、重合占持仓比例、重合占策略比例、重合市值权重，以及两侧各自漏掉的标的。

这轮只做**只读观察**，不做自动调仓，也不把重合结果包装成买卖建议。

## 2. 工具

### 2.1 `get_paper_portfolio`

读取指定模拟盘账户，未指定时优先 `default`，否则取最早创建的账户。

返回内容：

| 区域 | 字段 | 口径 |
| --- | --- | --- |
| 账户 | `id`、`name`、`status`、`cash`、`market_value`、`total`、`initial_cash`、`total_pnl`、`total_pnl_pct` | `total` 为现金 + 持仓市值 |
| 持仓 | `symbol`、`name`、`qty`、`avg_cost`、`close`、`market_value`、`pnl`、`weight_pct`、`holding_weight_pct` | `weight_pct` = 个股市值 / 账户总资产；`holding_weight_pct` = 个股市值 / 持仓总市值 |
| 集中度 | `top1_weight_pct`、`top3_weight_pct`、`hhi` | 按持仓内权重计算，HHI 为持仓内权重平方和 |
| 回合 | `stats` | 复用 `paper.stats()` 的 FIFO 回合统计 |
| 估值质量 | `valuation.price_source`、`quote_coverage_pct` | 有最新行情用行情；缺失时回退成本价，并明确标注 `cost` 与覆盖率 |
| 其他 | `holdings_count`、`unrealized_pnl`、`nav`、`open_orders`、`accounts` | `accounts` 返回账户列表，便于模型回显实际账户 |

账户不存在时直接报错并列出可用账户，不静默回退到另一个账户。

### 2.2 `compare_paper_strategy`

执行一个指定策略，并把策略命中行与当前模拟盘持仓按 **6 位证券代码**比对。

返回内容：

- `overlap`：重合标的，保留持仓原始字段，并附 `strategy_rank` 和 `strategy_row`。
- `overlap_ratio_of_holdings_pct`：重合数 / 持仓数。
- `overlap_ratio_of_selected_pct`：重合数 / 策略 `total`。
- `overlap_market_value`、`overlap_weight_pct`：重合持仓市值 / 账户总资产。
- `held_not_selected`：持仓但策略未选。
- `selected_not_held`：策略选中但未持仓。
- `selected_count`、`selected_rows_returned`：策略总数与实际返回行数，避免把前 N 行当成全量。

代码字段兼容 `symbol`、`code`、`stock_code`、`证券代码`、`代码`。没有账户或空仓时仍返回策略选中但未持仓清单，不报「无数据」。

### 2.3 能力位

| 工具 | 能力位 | free | pro / admin |
| --- | --- | --- | --- |
| `get_paper_portfolio` | `portfolio_read` | 可用 | 可用 |
| `compare_paper_strategy` | `cross_domain` | 拒绝 | 可用 |

执行层仍由 `check_tool_allowed` 二次校验，免费账号即使绕过前端也拿不到跨域结果。

工具总数从 P1-A 的 30 增至 **32**。

## 3. 提示词与快捷指令

- prompt 增加模拟盘使用策略：账户、持仓、权重、集中度、回合统计走 `get_paper_portfolio`；问持仓与策略重合走 `compare_paper_strategy`，不要先 `run_strategy` 再自行口算。
- prompt 明确重合结果是观察项，不是买卖建议。
- 新增快捷指令 `paper-overlap`，分组「我的与个股」，标签「持仓和策略重合多少」，要求先看模拟盘持仓，再执行一个当前策略，给出重合比例与两侧漏掉项。

## 4. 页面上下文

| 页面 | 路由 | 上报字段 |
| --- | --- | --- |
| 模拟盘 | `/paper` | `account`、`account_name`、`status`、`holdings_count`、`total`、`cash` |
| 信号库 | `/signals` | `active_section`、`custom_signal_count`、`enabled_custom_count`、`builtin_count` |
| 策略 | `/screener` | `asset_type`、`active_strategy`、`as_of`、`result_count`、`filtered_count`、`pending_strategy_count`、`timeframe_filter` |

`AssistantLauncher` 为 `/paper` 增加「模拟盘」页面标签。`Paper.tsx` 的上报 effect 放在条件返回之前，避免 Rules of Hooks 违规。

策略页 `result_count` 优先取已加载的结果行数；结果行还没加载时回退到策略卡片的命中计数 `hitCounts[activeStrategy]`，避免页面卡片显示 100 只、上下文却报 0。

## 5. 测试

新增 `backend/tests/test_assistant_paper_tools.py`，6 个用例：

1. 账户权重、持仓内权重、前 3 集中度、HHI、成本价降级、回合统计。
2. 非法账户报错并列出可用账户。
3. 持仓/策略重合：重合 1 只、持仓重合率 50%、策略重合率 33.33%、重合权重 10%、两侧清单正确。
4. free 无 `cross_domain`；`get_paper_portfolio` free 可用；pro 可用 `compare_paper_strategy`。
5. 空持仓账户仍能返回策略选中但未持仓清单。
6. 两个新工具 schema 已注册。

执行结果：

```text
P1-B 专项：6 passed
P1-A + P1-B + 用户隔离：20 passed
助手全量：55 passed, 1 failed
```

失败项是既有的 `test_create_signal_strategy_roundtrip`，原因是该用例假设写入路径固定为临时目录下的 `user_data/custom_signals`，与用户私有目录改造后的实际路径不一致，不是 P1-B 引入。

前端 `npx tsc -b` 与 `npm run build` 均通过；构建只有既有的 chunk 体积提示和 Tailwind `ease-[...]` 歧义提示。

## 6. 浏览器验收

环境：`https://beta.lazhuzai.com`，当前登录账号为管理员。

### 6.1 模拟盘页

页面显示「还没有对比账户」。助手回答：

> 你的模拟盘还没有创建任何账户。工具返回 `initialized=false`、`accounts=[]`。

说明 `get_paper_portfolio` 已真实执行，并且在无账户时给出明确空状态，不是编造持仓。

### 6.2 持仓/策略重合

在 `/paper` 问「我的持仓和当前策略重合多少？」，助手调用 `get_paper_portfolio` 后说明没有持仓可比对，并列出两条路径：先建模拟盘账户，或直接跑一个策略看候选清单。没有虚构重合比例。

因此**有持仓场景的重合数值由单元测试覆盖**（固定账户：初始资金 100000、现金 80000、两只持仓各 100 股 @100、重合 1 只、重合权重 10%）。当前管理员账号在用户隔离目录下没有模拟盘账户，未做真实持仓的浏览器数值验收。

### 6.3 策略页上下文

在 `/screener` 加入「布林突破」并加载结果后提问，助手读到：

- `active_strategy=boll_breakout`
- `result_count=100`
- `filtered_count=100`
- `as_of=2026-12-14`
- `pending_strategy_count=0`

第一次验证时，页面只加载了策略卡片摘要、没有加载结果行，上下文报 `result_count=0`，助手用 `run_strategy` 复核后给出 100，并主动指出两个口径不一致。随后前端改为在结果行未加载时回退到卡片命中计数 `hitCounts[activeStrategy]`；重新构建部署并加载结果后，上下文已直接返回 100。

### 6.4 信号库上下文

在 `/signals` 提问，助手读到：

- `active_section=custom`
- 自定义信号 2 条，均已启用
- 内置信号 23 条

页面本身也显示「自定义信号 2」「内置信号 23」，上下文与页面一致。

## 7. 部署

- 后端：`tools.py`、`roles.py`、`prompt.py`、`test_assistant_paper_tools.py` 已复制进容器 `tsp`，并 `docker restart tsp`。
- 前端：`frontend/dist` 已复制到容器 `/app/static/`。
- 健康检查：`GET /api/health` 返回 200。
- 容器启动约 40 秒完成 enriched 缓存预热，预热期间健康检查会短暂不可用。

## 8. 已知限制

1. 当前管理员账号在用户隔离后的 `paper/accounts` 下没有账户；旧全局 `data/user_data/paper/accounts/default` 不会自动出现在新租户目录。真实持仓的重合问答需要在页面新建账户并录入买入后再验收。
2. `compare_paper_strategy` 只比对策略实际返回的行（默认最多 30 行）。策略 `total` 大于返回行数时，`selected_not_held` 只是已返回部分的差集，回答需同时看 `selected_rows_returned`。
3. 持仓价格缺失时回退成本价，`valuation.price_source=cost`；回答不能把成本价说成实时价。
4. 策略页 `result_count` 依赖前端加载状态；本次已加卡片计数回退，但若策略卡片本身还没有命中计数，仍会是 0。
5. 重合结果只按代码匹配，不处理同一标的的不同市场代码、可转债与正股的关联，也不做行业中性化。

## 9. 下一步建议

- P1-C：消息面/公告菜单，先做「公告 → 个股 → 板块」的实体关联。
- P1-D：监控中心，补 `get_monitor_rules`、`get_alerts`，让助手能解释「为什么今天弹了这条提醒」。
- 在用户隔离数据迁移方案确定后，补一次真实模拟盘账户的浏览器重合验收。
