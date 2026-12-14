# P2-A 跨菜单关系最小闭环

> 规划见 [`docs/ai-assistant-v2-plan.md`](ai-assistant-v2-plan.md)。本阶段先做可验证的关系查询，不建图数据库、不上 P3 套利雷达。

## 1. 范围

3 个查询模板、2 个只读工具：

| 模板 | 工具 | 数据链 |
| --- | --- | --- |
| 转债 → 正股 → 行业 | `get_entity_relations` | 转债快照 → 正股行情 → 行业归属 → 行业成交占比/排名/前五集中度 |
| 指数 → 市场指标 | `get_entity_relations` | 指数近 1/5/20 日表现 → 市场指标读数 → 前5%成交占比相关性 |
| 持仓 → 信号 → 策略 | `get_portfolio_overlap` | 模拟盘持仓 → 启用自定义信号命中 → 指定策略重合名单/比例/仓位 |

约束：

- 每个回答至少引用两个菜单的数据，数字带 `as_of`。
- 关系缺失写 `data_gaps`，不补造；相关性不表述为因果。
- 两工具均映射 `CAP_CROSS_DOMAIN`，免费版工具列表不挂载、执行层拒绝。
- 没有引入图数据库；实体 ID 在工具内即时拼接，稳定格式见第 3 节。

## 2. 工具行为

### 2.1 `get_entity_relations`

参数：

- `entity_type`：`cb` / `stock` / `industry` / `index`，兼容「转债」「可转债」「指数」等中文别名。
- `code`：转债 6 位代码、股票代码、行业名称、指数名称或代码。
- `limit`：关系条数上限 1–20，默认 8。

返回：

- `entity`：`type / id / name / as_of / source / facts`。
- `relations`：关系数组，每条带 `relation / target / as_of / source`。
- `data_gaps`：缺失原因；去重后返回。
- `note`：口径说明。

关系类型：

- `has_underlying_stock`：转债 → 正股，带正股收盘价、当日涨跌幅。
- `belongs_to_industry`：股票 → 行业。
- `industry_crowding`：行业成交占比、排名、前五集中度、前五行业；可选 top members。
- `has_convertible_bond`：正股 → 同一正股的可转债。
- `index_market_context`：指数 → 前5%成交占比、全A成交额、行业集中度、ETF 净申购、大小盘比值。
- `index_top5_concentration_correlation`：指数 → 前5%成交占比的 `pre2020 / window2020 / recent500` 相关系数。

### 2.2 `get_portfolio_overlap`

参数：

- `account`：可选，模拟盘账户 id；不传时按租户内默认/首个账户。
- `strategy_id`：可选，指定策略 id。

返回：

- `initialized`、`account`、`holdings_count`、`holdings` 摘要。
- `signals`：每个启用信号的 `evaluated`、`market_hit_count`、`holdings_hit`（带权重/市值）。
- `strategy`：传 `strategy_id` 时返回 `selected_count / overlap_count / overlap_pct / weight_overlap_pct / overlap / held_not_selected / selected_not_held`。
- `links`：`holdings_hit_by_signals`、`holdings_overlap_strategy`。
- `data_gaps`：未建账户、信号库为空、信号缺依赖字段、未传策略等。

信号评估使用仓库预计算 enriched 历史（含 `ma20`、`vol_ratio_5d` 等派生列），不再直接读原始 `kline_daily_enriched` 分区；原始分区只有行情列，直接评估会把所有依赖均线的信号误报为「缺字段」。

## 3. 实体 ID 与口径

实体 ID：

- `cb:<6位代码>`
- `stock:<symbol>`，如 `stock:603163.SH`
- `industry:<行业名>`，如 `industry:专业工程`
- `index:<代码>`，如 `index:000300.SH`
- `strategy:<id>`、`metric:tc_top5_share`、`market:metrics`

指数别名：

| 名称 | 代码 |
| --- | --- |
| 上证 / 上证指数 / 上证综指 | `000001.SH` |
| 沪深300 | `000300.SH` |
| 中证1000 | `000852.SH` |
| 创业板 / 创业板指 | `399006.SZ` |
| 科创50 / 科创板指 | `000688.SH` |
| 科创综指 | `000680.SH` |

行业口径：

- 关系里的行业分类优先用东财行业 `ext_data/ext_hy_em`（5931 个 symbol，粒度更细、覆盖更全）；缺失时回退同花顺 `ext_hy_ths`（3007 个 symbol）。
- 市场指标页「前5行业成交占比」仍用同花顺行业。两者不是同一张分类表，不能把关系里的 `industry_concentration_top5_pct` 直接叫作页面口径。
- `industry_crowding` 额外返回 `page_metric`（`ind_conc5` 最新值、`as_of`、页面前五名单），页面口径单独引用。
- 成交额来自最新交易日 `kline_daily_enriched` 快照；行业分类覆盖不到的股票不进入分母，占比与页面曲线可能有小幅差异。

相关性：

- 只返回本地已有的 `tc_top5_share` 相关系数，窗口为 `pre2020`、`window2020`、`recent500`。
- 不提供 ETF 净申购与指数的相关系数；问到这一点时明确写 `data_gaps`，不外推。
- 相关性只描述统计方向，不构成因果，也不作为买卖依据。

## 4. 实现位置

| 文件 | 内容 |
| --- | --- |
| `backend/app/custom/assistant/tools.py` | 指数别名、行业映射、个股面板/行业拥挤度/指数表现/市场指标关系、信号评估、两个工具实现、schema 注册、摘要 |
| `backend/app/custom/assistant/roles.py` | 两工具映射 `CAP_CROSS_DOMAIN` |
| `backend/app/custom/assistant/prompt.py` | 「跨菜单关系(Pro)」提示词段与行业口径约束 |
| `backend/tests/test_assistant_cross_menu.py` | 5 个用例：转债链路、指数关系、持仓信号重合、未建账户、能力位/schema |

工具总数：38 → 40。

## 5. 验证

### 5.1 自动化

```bash
docker exec -w /app tsp /app/.venv/bin/python -m pytest -q \
  tests/test_assistant_cross_menu.py \
  -o asyncio_mode=auto -o asyncio_default_fixture_loop_scope=function
```

结果：`5 passed`。

助手全量：

```bash
docker exec -w /app tsp sh -c '/app/.venv/bin/python -m pytest -q \
  tests/test_assistant*.py \
  -o asyncio_mode=auto -o asyncio_default_fixture_loop_scope=function'
```

结果：`72 passed`。

顺带修复了此前一直失败的 `test_create_signal_strategy_roundtrip`：自定义信号实际写到 `tenant.priv_base()/custom_signals`，测试却去 `tmp_path/user_data/custom_signals` 找文件。测试改为 monkeypatch 私有根，不再写入全局 `user_data`。

### 5.2 真实浏览器（测试账号，临时 Pro）

测试账号 `p0test@lazhuzai.com`（`user_id=47`）临时改为 Pro 验证跨域工具，验收后已恢复 free。

问题一：

> 圣晖转债 113712 的正股是哪只？它属于什么行业，这个行业当前成交拥挤度如何？

回答要点：

- 正股圣晖集成 `603163.SH`，行业专业工程（东财口径）。
- 正股收盘 56.60，当日 -1.0%。
- 行业成交占比 0.31%，排名第 74；行业前五集中度 28.8%（半导体 11.82%、通信设备 5.26%、IT服务Ⅱ 4.74%、通用设备 3.54%、汽车零部件 3.45%）。
- 转债价格 157.30、转股价值 85.16、溢价率 84.70%、双低 242.0（311 只中第 247）。
- 全程标注 `as_of=2026-12-14`。

口径修正后的复验（新开会话）：

- 回答把 28.8% 明确写成「专业工程所属的东财行业分类榜中前 5 名的合计占比」，并单列「市场指标页前5行业成交占比」40.6%（同花顺口径前五：电子信息、电子器件、机械行业、次新股、汽车制造）。
- 结尾明确提示「两者名称相近但口径不同，不能混用」，不再把行业前五集中度说成全市场前 5% 成交占比。
- 同轮回答仍给出行业成交占比 0.31%、排名 74（东财口径），与页面读数分开标注来源。

问题二：

> 沪深300 当前走势，与市场前5%成交集中度、ETF净申购是什么关系？最近500日相关性多少？

回答要点：

- 沪深300 收盘 3998.26，当日 +0.21%，近 5 日 +0.10%，近 20 日 +0.46%，成交额 4046.45 亿。
- 前5%成交占比 40.9%（近 5 年分位 59%，中性）。
- 相关性：近 500 日 +0.27；2020 年以来 +0.17；2020 年之前 -0.23。
- ETF 净申购：当日 -1.0 亿、5 日 +9 亿、占规模 -0.01%、正申购天数占比 44%、近 5 年分位 43%。
- 明确说明本地没有 ETF 净申购与沪深300 的相关系数，未编造。

问题三：

> 我的模拟盘持仓被哪些启用信号命中？请列出命中的信号和持仓。

为验证正向路径，在测试账号租户内临时创建 1 个模拟盘账户（`600519.SH`，100 股）与 1 条启用信号（`close > 1000`）：

- `get_portfolio_overlap` 返回账户 `acc_p2a`、持仓 1 只、信号 `csg_p2a_price` 命中 1 只、持仓 600519.SH 权重 100%。
- 回答同时引用 `get_portfolio_overlap` 与 `list_signals`，信号评估 `as_of=2026-12-14`、持仓快照 `2026-12-15`。
- 未传 `strategy_id` 时明确写「未做持仓与策略重合」。
- 验收后已删除临时账户与信号文件。

### 5.3 免费边界

`test_cross_menu_capability_and_schemas` 断言：

- 两工具均映射 `CAP_CROSS_DOMAIN`。
- free 角色执行被拒绝。
- pro 角色放行。
- `build_tool_schemas()` 包含两工具。

## 6. 已知问题与后续

1. 行业口径仍是「东财关系 + 同花顺页面」双轨。回答必须分开表述；后续若要完全同口径，需要把页面指标切到同一分类表，或在图谱层做行业名映射。
2. ETF 净申购与指数的相关性本地没有序列，当前只报读数。要做「ETF 资金 → 指数」关系，需要先补 ETF 日频净申购与指数收益的联合样本。
3. `get_portfolio_overlap` 只在传 `strategy_id` 时计算策略重合；不传时不做默认策略推断，避免把「全策略库」误当成用户策略。
4. 本阶段实体 ID 是即时拼接，没有持久化注册表；同名行业、指数别名冲突靠白名单控制。后续建图时需要补实体注册与冲突解析。
5. 部署注意：`docker cp src_dir tsp:/app/app/custom/assistant` 在目标目录已存在时可能嵌套为 `.../assistant/assistant`，不会覆盖旧文件。后端改动按单文件 `docker cp`，再用 `grep` 确认容器内文件包含新符号；前端改动复制 `frontend/dist` 后必须 `tab.reload()`。
