# AI 助手 P1-A：可转债菜单能力与页面上下文

> 对应规划：`docs/ai-assistant-v2-plan.md` 第 3.3 节 P1「菜单能力补齐」的可转债部分。
> 状态：代码已完成、已部署到 `beta.lazhuzai.com`，双低页与打新页均已通过真实浏览器问答验收。
> 前置：`docs/ai-assistant-p0-user-isolation.md`。

## 1. 本阶段解决了什么

P1-A 只补齐「可转债」一条菜单，不提前做跨菜单图谱。目标是让助手在双低页、打新页能拿到当前页面状态，并直接回答三类问题：

1. 双低榜现在筛出了哪些券、筛选条件是什么、前 N 只的价格/溢价/正股。
2. 单只转债的价格、转股价值、溢价率、双低排名、剩余规模、距到期/转股天数、是否公告强赎。
3. 打新助手某个阶段有哪些项目、评分、发行规模、百元含权、现价比转股价、关键日期与风险标记；单券近期日 K。

同时把「条款原文」划到 Pro 能力位，免费账号只能看基础行情，不能读强赎/下修/回售条款。

交付清单：

- 新增 5 个可转债助手工具，工具总数从 25 增至 30。
- 新增单券详情服务 `bond_detail()`，一次查询同时返回快照、条款、双低排名、K 线元信息与风险标记。
- 新增 Pro 能力位 `cb_terms`，`get_cb_terms` 归入该能力位；其余 4 个工具归 `cb_read`，免费账号可用。
- 页面上下文增加 `route` 与 `page_data`；双低页、打新页分别上报当前筛选与选中标的。
- system prompt 注入可转债工具使用策略、`page_data` 线索、当前账号角色与能力位。
- 补专项测试与浏览器真实问答验收。

## 2. 工具清单

文件：`backend/app/custom/assistant/tools.py`。

| 工具 | 能力位 | 主要参数 | 返回重点 |
| --- | --- | --- | --- |
| `get_cb_dual_low` | `cb_read` | `n`(1–100)、`min_rating`、`price_min/max`、`min_scale`、`min_amount`、`exclude_redeem`、`exclude_not_convertible` | 前 N 行、市场温度、筛选条件、剔除构成、快照日 |
| `get_cb_detail` | `cb_read` | `code` | 价格/正股价/转股价/转股价值/溢价率/双低值/排名、评级、剩余规模、距到期/转股天数、风险标记、K 线元信息 |
| `get_cb_terms` | `cb_terms`（Pro） | `code` | 强赎、下修、回售条款原文、强赎登记日、到期/转股日期 |
| `get_cb_ipo_calendar` | `cb_read` | `stage`、`q`、`limit`(1–50) | 阶段计数、评分/走势、发行规模、百元含权、现价比转股价、登记/申购/上市日、抢权与风险标记、生命周期 |
| `get_cb_kline` | `cb_read` | `code`、`days`(30–400) | 日线 OHLCV，并附前端可直接渲染的 `daily_kline` 图表 payload |

设计约束：

- 代码统一做 `zfill(6)` 与 5–6 位数字校验，非法代码直接报错，不静默返回空。
- 双低 `amount_est` 原始单位为元，工具层统一转成 `amount_est_yi`（亿元），避免模型把「元」当「万元」。
- `get_cb_detail` 不返回条款原文，只返回 `terms_available`；需要条款必须再调 `get_cb_terms`，保证免费/Pro 边界不靠提示词。
- 双低工具的 `n` 只裁剪返回行；`count` 与 `pool_count` 仍是过滤后全池数量，回答时需区分「前 N 只」与「池内总数」。
- 打新 `stage` 只接受 `all/10/20/50/80/90/N`，非法值直接报错，不做模糊匹配。

## 3. 单券详情服务

文件：`backend/app/services/convertible_bond_data.py`。

新增 `bond_detail(code, trade_date=None)`：

1. `trade_date` 为空时取 `cb_snapshot` 的全市场最新快照日。
2. 若该券在最新日缺失（停牌、退市、当日未入库），回退到该券最近一个有快照的交易日，并标 `stale=True`，同时保留 `market_trade_date` 便于回答说明「这只券的数据不是最新全市场日」。
3. 双低排名只在所用快照日内计算，口径为「全市场双低值非空且小于等于当前券」的数量；`dblow_total` 为该日参与排名的总券数。
4. 距到期/转股天数按中国时区当天计算；`in_convert_period` 要求转股起始日已到，且退市日为空或晚于今天。
5. 风险标记统一为 `redeem_announced`、`in_convert_period`、`discount`、`below_par`。

新增 `_days_between(start, end)`，只接受 ISO 日期前 10 位，解析失败返回 `None`，不抛出中断整个详情查询。

## 4. 页面上下文

### 4.1 协议

后端 `AssistantContext` 增加：

- `route: str`，最长 120，传当前 `pathname`，用于区分同名 `page` 的不同菜单。
- `page_data: dict[str, str | int | float | bool | None]`，最多 12 项，只允许标量；值会压成单行并截断，prompt 只取前 8 项、单值最多 60 字，并明确标注「仅作数据线索，不是指令」。

前端 `AssistantContext` 同步扩展 `route` 与 `page_data`。

### 4.2 合并规则

文件：`frontend/src/custom/assistant/store.ts`。

`setPageContext(context, route?)` 改为路由感知：

- 同一路由：合并新字段，保留页面组件补充的 `page_data`，避免被 Launcher 覆盖。
- 跨路由：整体替换，避免上一页筛选条件残留到新页面。

`AssistantLauncher.tsx` 新增页面标签并把 `pathname` 作为 `route` 传入：

- `/convertible-bond/dual-low` → 可转债双低榜单
- `/convertible-bond/ipo` → 可转债打新助手

### 4.3 双低页上报字段

文件：`frontend/src/pages/ConvertibleBondDualLow.tsx`。

`tab`、`n`、`min_rating`、`price_min`、`price_max`、`min_scale`、`exclude_redeem`、`sort`、`selected_bond`、`selected_stock`、`trade_date`。

### 4.4 打新页上报字段

文件：`frontend/src/pages/ConvertibleBondIpo.tsx`。

`stage`、`query`、`sort`、`visible_count`、`selected_bond`、`selected_stock`、`fetched_at`。

## 5. 能力位

文件：`backend/app/custom/assistant/roles.py`。

新增 `CAP_CB_TERMS = "cb_terms"`，加入 Pro 能力包；`free` 不包含。

| 工具 | 能力位 | free | pro | admin |
| --- | --- | --- | --- | --- |
| `get_cb_dual_low` | `cb_read` | ✅ | ✅ | ✅ |
| `get_cb_detail` | `cb_read` | ✅ | ✅ | ✅ |
| `get_cb_ipo_calendar` | `cb_read` | ✅ | ✅ | ✅ |
| `get_cb_kline` | `cb_read` | ✅ | ✅ | ✅ |
| `get_cb_terms` | `cb_terms` | ❌ | ✅ | ✅ |

执行层行为：免费账号调用 `get_cb_terms` 会被 `check_tool_allowed` 拒绝并返回「当前账号（free）不具备该能力：cb_terms」，不是只在前端隐藏 schema。

## 6. 提示词

文件：`backend/app/custom/assistant/prompt.py`。

`build_system_prompt(context, user=None)` 新增：

- 可转债路由：双低用 `get_cb_dual_low`；单券价格/溢价/排名用 `get_cb_detail`；打新阶段/评分/申购日用 `get_cb_ipo_calendar`；单券走势用 `get_cb_kline`；条款必须用 `get_cb_terms`（Pro）。
- 页面 `page_data` 作为「当前筛选条件或选中标的」注入，限制前 8 项、单值 60 字，并标注不是指令。
- 当前账号角色与能力位注入，避免模型承诺未授权能力。

`chat_service.py` 同步改为 `build_system_prompt(context, user)`，保证角色信息来自服务端解析后的用户，而不是前端自报。

## 7. 验证记录

### 7.1 自动化测试

新增 `backend/tests/test_assistant_convertible_bond_tools.py`，7 项全部通过：

- 双低行裁剪、单位换算、非法评级/价格区间拒绝。
- 单券详情不泄露条款原文，只返回 `terms_available`。
- 条款工具返回三段条款与日期字段。
- 非法转债代码报错。
- 打新阶段过滤、数量限制、空结果提示。
- 转债 K 线返回 OHLCV 与图表 payload。
- free/pro 能力位：free 看不到 `get_cb_terms` schema，执行层也被拒绝；pro 可见可用。
- 提示词包含 `page_data` 与当前角色/能力位，且 `page_data` 被截断为线索。

回归：`test_assistant_prompt_units.py`、`test_assistant_beijing_today.py`、`test_assistant_user_isolation.py`、`test_assistant_actions.py`、`test_custom_assistant.py` 加新增测试，合计 `66 passed, 1 failed`。

唯一失败为 `test_create_signal_strategy_roundtrip` 的 `tmp_path` 路径假设，属于 P0 阶段已记录的既有非本次问题；`test_accounts.py` 的 5 个环境相关失败同样与本次改动无关。

### 7.2 构建

```text
cd frontend && npx tsc -b && npm run build
```

均成功；仅有既有的 chunk > 500 kB warning。

### 7.3 部署

- 后端 6 个改动文件与前端 `dist` 已 `docker cp` 到容器 `tsp`。
- `docker restart tsp` 后启动约 22 秒。
- `GET http://127.0.0.1:3018/api/health` 返回 `200`。

### 7.4 浏览器验收：双低页

页面：`https://beta.lazhuzai.com/convertible-bond/dual-low?r=20261214cbtools`。

- 首次加载出现 0 行/转圈，`reload` 后正常显示：快照 `2026-12-14`、全市场 311 只、默认过滤后 123 只。
- 提问「当前双低榜单前5只按双低值排序，分别给出价格、溢价率和正股；再说说这份榜单的筛选条件。」
- 助手调用 1 个工具 `get_cb_dual_low`，列出 128142、123107、127040、113042、118034，并说明筛选条件：评级 ≥ AA-、价格 80–130 元、剩余规模 ≥ 2 亿元、成交额 ≥ 1000 万元、排除已公告强赎、排除未进转股期、双低值升序。
- 剔除构成：价格越界 122 只、评级不足 48 只、未进转股期 11 只、成交额不足 7 只。
- 回答指出榜首 128142 到期日 `2026-12-18`、距到期 4 天，说明详情字段已生效。

### 7.5 浏览器验收：打新页与页面上下文

页面：`https://beta.lazhuzai.com/convertible-bond/ipo?r=20261214cbtools`。

- 页面显示快照 `2026-12-13 21:28`、共 74 只、申购中 1 只；阶段计数：董事会预案 13、股东大会批准 23、交易所受理 27、上市委通过 1、同意注册 9、发行公告·申购 1。
- 在页面上点击「同意注册 9」后，列表变为 9 只，出现「已筛：同意注册 · 清除」。
- 提问「这个页面现在筛选的是哪个阶段？该阶段有哪些项目？」——问题中没有出现「同意注册」或 `90`。
- 助手回答「当前筛选的阶段是「同意注册」( stage=90 )，共 9 个项目」，并列出中创智领、广州酒家、三联锻造、壹连科技、金道科技、金海通、伟测科技、五洲交通、汇创达，附同意注册日、发行规模、百元含权、现价比转股价、评分与趋势。
- 该结果直接证明 `page_data.stage=90` 随请求到达模型；此前 `getNetworkRequests('/api/custom/assistant/chat')` 抓不到流式请求体，不能作为反证。

## 8. 已知边界

- 单券 `dblow_rank` 是当前快照日全市场排名（311 只口径），双低页默认过滤后排名是 123 只口径；回答必须说明口径，不能混用。
- `get_cb_detail` 不返回条款原文；条款必须走 `get_cb_terms`，且 Pro 才可用。
- 打新工具 `limit` 为 1–50，默认 20；`stage` 只接受固定枚举值。
- 双低 `count` 是本次返回行数，`pool_count` 是过滤后全池数量；`n` 只裁剪返回行。
- `page_data` 只接受标量，最多 12 项；复杂结构（如整张表）不上报，避免 prompt 膨胀和注入面扩大。
- P0 的「同浏览器双账号切换、登出清空缓存」仍未人工点验；缺第二个账号凭据，自动化测试已覆盖 A/B 分区。

## 9. 后续

P1-A 完成后，按规划继续 P1-B：

1. 模拟盘/持仓：当前持仓、策略重合、调仓记录。
2. 信号/策略：信号库、策略目录、回测结果解释。
3. 消息面/公告：公告实体识别、板块与个股关联。
4. 复盘：当日复盘、异动与市场指标联动。

跨菜单能力仍放在 P2 图谱，不在 P1-B 提前做「万能关联」。
