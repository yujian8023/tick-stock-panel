# AI 助手 P0：用户级会话隔离、能力包与审计

> 对应规划：`docs/ai-assistant-v2-plan.md` 第 3.1、3.2 节。
> 状态：P0 已落地并部署到 `beta.lazhuzai.com`，等待多人账号的最终浏览器验收。

## 1. 本阶段解决了什么

P0 不做跨菜单知识图谱，也不做套利雷达。目标只有一件事：**把「一个浏览器共用一个助手」改成「一个账号一个助手」**，并让能力差异由服务端强制执行，而不是靠提示词约束。

具体交付：

1. 会话、消息、记忆、工具审计全部落到服务端 SQLite，所有查询以 `user_id` 为第一过滤条件。
2. 前端本地缓存按 `assistant.sessions.v1.<uid>` 分区；服务端为权威源，本地只做离线兜底；登出清空。
3. 工具 schema 按角色/能力包裁剪，执行前再做一次权限校验；未登记能力的工具默认仅管理员可用。
4. 工具审计记录 `user_id / session_id / tool / args_hash / status / elapsed_ms`，参数只存摘要哈希。
5. 补了用户隔离测试与真实浏览器会话持久化验收。

## 2. 数据模型

新增独立库 `data/user_data/assistant.db`，不与 `users.db` 混放，避免账号库和助手数据互相影响。

| 表 | 主键 / 唯一约束 | 关键字段 | 说明 |
| --- | --- | --- | --- |
| `sessions` | `(user_id, id)` | `title / created_at / updated_at / archived / payload` | 前端完整会话 JSON 存在 `payload`，保留工具足迹、确认卡、图表 |
| `messages` | `(user_id, id)` | `session_id / role / content / created_at` | 只拆 `user/assistant` 文本，便于后续检索；工具足迹仍在 payload |
| `memory` | `(user_id, key)` | `kind / value / confidence / source / expires_at` | P0 只落 API，暂无前端 UI |
| `audit` | 自增 id | `user_id / session_id / tool / args_hash / status / elapsed_ms` | 不存原始参数，只存 SHA-256 前 16 位摘要 |

约束与边界：

- 每个账号最多保留 20 个会话，服务端在保存时自动裁剪更老的会话及其消息。
- 单会话 payload 上限 4 MiB，消息上限 200 条，文本单条上限 20,000 字符。
- 会话 id 只允许 `[A-Za-z0-9_-]{1,64}`，防止路径/键注入。
- SQLite 使用 WAL；每次操作独立连接并及时关闭，避免长连接占用。
- 审计写入失败只记 warning，不阻断对话主流程。

## 3. 服务端接口

在 `/api/custom/assistant` 下新增：

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| `GET` | `/sessions?limit=20` | 当前用户最近会话，按更新时间倒序 |
| `PUT` | `/sessions/{session_id}` | 按 `user_id + id` upsert 完整会话；body.id 必须与路径一致 |
| `GET` | `/sessions/{session_id}` | 读取当前用户的单个会话，跨用户返回 404 |
| `DELETE` | `/sessions/{session_id}` | 删除当前用户的会话与消息，跨用户返回 404 |
| `GET` | `/memory` | 当前用户有效记忆 |
| `PUT` | `/memory` | 写入/覆盖显式记忆 |
| `DELETE` | `/memory/{key}` | 删除记忆 |
| `GET` | `/capabilities` | 返回当前角色与能力位快照 |
| `POST` | `/chat` | 原有对话接口；新增 `session_id` 字段，用于审计归因 |

用户身份来源：

- 账号 cookie 由全局 `auth_middleware` 解析并注入 `request.state.user`，与会话接口使用同一身份。
- 旧面板密码会话没有账号，沿用 `user_id=0` 的单用户兼容语义；新账号体系下不会出现跨账号复用。
- `/api/custom/assistant/*` 不在开放 API Token 的 scope 清单内，Bearer Token 无法绕过账号态访问会话接口。

## 4. 前端缓存与同步

文件：`frontend/src/custom/assistant/store.ts`、`client.ts`。

行为：

1. `initAssistantStore()` 启动时先请求 `/api/accounts/me` 解析 uid。
2. 只有确认 uid 后，本地 key 才使用 `assistant.sessions.v1.<uid>`。
3. 账号接口只把 `401` 视为未登录；网络错误/5xx 直接向上抛，初始化终止，**不回退到未分区旧 key**，避免把上一账号缓存误认为当前账号数据。
4. 服务端返回非空会话时，覆盖本地并设为权威结果；服务端为空、本地有当前账号缓存时，保留本地并异步回传。
5. 会话变更后 700ms 防抖保存；流式生成期间不写服务端，生成结束后统一落库。
6. 删除会话时同步调用服务端 DELETE；登出调用 `clearAssistantCache()`，移除当前分区 key 和旧版 `assistant.sessions.v1`，并重置内存态。
7. 旧版未分区 `assistant.sessions.v1` 不自动继承，也不提示迁移。P0 选择「不迁移」而不是规划中的「首次登录询问」，原因是无法可靠判断旧对话属于哪个账号，任何自动归属都可能造成跨账号泄露。

## 5. 能力包矩阵

文件：`backend/app/custom/assistant/roles.py`。

| 能力位 | free | pro | admin |
| --- | --- | --- | --- |
| `market_read` 行情/指数/市场总览 | ✅ | ✅ | ✅ |
| `stock_research` 个股/财务/因子 | ✅ | ✅ | ✅ |
| `portfolio_read` 自选/持仓只读 | ✅ | ✅ | ✅ |
| `signals_read` 信号只读 | ✅ | ✅ | ✅ |
| `strategy_read` 策略目录 | ✅ | ✅ | ✅ |
| `strategy_run` 跑选股 | ✅ | ✅ | ✅ |
| `backtest` 回测 | ✅ 10 次/月 | ✅ 200 次/月 | ✅ 不限 |
| `watchlist_write` 加自选 | ❌ | ✅ | ✅ |
| `signals_write` 生成信号 | ❌ | ✅ | ✅ |
| `cb_read` 可转债基础读取 | ✅ | ✅ | ✅ |
| `cross_domain` 跨菜单 | ❌ | ✅ | ✅ |
| `arbitrage` 套利雷达 | ❌ | ✅ | ✅ |
| `data_admin` 数据同步/运维 | ❌ | ❌ | ✅ |

实现规则：

- 每个工具必须登记到 `TOOL_CAPABILITIES`；未登记默认 `admin_only`，新工具不会因漏登记而泄露给普通用户。
- `filter_tool_schemas` 按能力位裁剪发给模型的工具列表。
- `check_tool_allowed` 在执行前二次校验，防止模型幻觉或前端绕过。
- 管理员不受能力位限制，但仍受工具白名单约束。
- `run_backtest` 继续走 `backtest_monthly` 配额；免费版可用但限 10 次/月。

当前能力位只覆盖现有 25 个工具；`cross_domain` / `arbitrage` / `cb_read` 的部分工具等 P1/P2 接入，P0 先把能力语义和校验入口固定下来。

## 6. 工具审计

`chat_service` 在以下节点写入 `assistant_audit`：

- 权限拒绝 → `denied`
- 配额不足 → `quota`
- 确认卡被拒绝/超时 → `denied` / `expired` / 用户决策值
- 工具执行完成 → `ok` / `error`，并记录 `elapsed_ms`

审计只保存参数哈希，后续做用户级排障、能力使用统计和异常调用定位。`GET /memory` 等接口暂不暴露审计查询，避免 P0 扩大攻击面；需要时由管理员侧另开只读接口。

## 7. 验证记录

### 7.1 自动化测试

新增 `backend/tests/test_assistant_user_isolation.py`，7 项全部通过：

- A/B 用户会话分区、跨用户读取/删除失败
- 消息表与审计表按 `user_id` 分区
- 审计不落原始参数
- 记忆分区
- 能力包对 free/pro/admin 的 schema 过滤与执行层拒绝
- 所有已发布工具都登记了能力位
- 服务端会话裁剪到最近 20 个
- HTTP 会话接口按请求用户隔离

`test_custom_assistant.py` 与 `test_assistant_actions.py` 已加 autouse fixture，把审计库指到 `tmp_path`，避免测试把 `user_id=0` 的工具记录写进生产 `assistant.db`。

回归：

```text
test_assistant_user_isolation.py + test_custom_assistant.py
+ test_assistant_actions.py + test_accounts.py
60 passed, 6 failed
```

6 个失败均为已知的非本次改动问题：

- `test_create_signal_strategy_roundtrip`：测试把 `data_dir` 指到 tmp，但自定义信号实际走 tenant 私有目录，文件不在 tmp 下；属于既有测试路径假设问题。
- 5 个账号测试失败与容器内已有账号/邮件验证码/限流环境有关（重复注册返回 403、未登录 401、缺少 `dev_code` 等），不是 P0 权限代码导致。

### 7.2 浏览器验收

已用管理员账号在 `https://beta.lazhuzai.com/convertible-bond/dual-low` 完成：

- 新前端包加载后，助手不再显示旧版未分区历史。
- 发送一轮对话后，`assistant.db` 中出现 `user_id=1` 的会话与两条消息。
- 刷新页面并重新打开助手，会话仍在，说明服务端持久化生效。
- `GET /api/custom/assistant/sessions` 返回该会话；`GET /capabilities` 返回 `role=admin`、`unrestricted=true`。
- 本地缓存出现 `assistant.sessions.v1.1`，旧 `assistant.sessions.v1` 未被读取。

2026-12-14 补做双账号与登出验收，测试账号 `p0test@lazhuzai.com`（free，user_id=47）：

- 管理员登出后本地缓存：`assistant.sessions.v1` 与 `assistant.sessions.v1.1` 两个 key 均消失；`tf-query-cache` 被重置为空查询。
- 测试账号登录后助手为全新态，历史会话为空，未出现管理员的 15 条会话。
- `assistant.db` 按 `user_id` 分区：管理员 `user_id=1` 15 条，测试账号 `user_id=47` 1 条，互不混写。
- 数据隔离：管理员有 6 份归档复盘，测试账号问「最近一份已归档的复盘」返回 `found=false`、`available_dates=[]`；测试账号自选返回 `count=0`。
- 能力位：测试账号 `/capabilities` 为 `role=free`，能力只有 `backtest/cb_read/market_read/news_read/portfolio_read/signals_read/stock_research/strategy_read/strategy_run`，不含 `cross_domain/cb_terms/signals_write`；左侧「用户管理」入口也不显示。
- 配额：两轮问答后 `/api/accounts/status` 返回 `ai_daily.used=2/10`，服务端扣减生效。顶部配额最初不随对话刷新，已改为每轮 `runGeneration` 结束（含中断/报错）派发 `tf:assistant-quota-refresh` 事件，`UserBlock` 监听后失效 `account-me` 查询；浏览器实测从 `AI 1/10` 变为 `AI 2/10`，无需刷新页面。

未完成：

- 未用第二个真实付费账号验证 Pro 能力位；当前用 free 账号确认了 Pro 工具不可见、能力位不含 Pro 项。

## 8. 部署

- 后端文件已复制到容器 `/app/app/custom/assistant/*`，服务重启后生效。
- 前端 `npm run build` 通过，`dist` 已复制到容器 `/app/static`。
- 服务端数据库：容器 `/app/data/user_data/assistant.db`，宿主机 `/Users/yujian/aicoding/aistock/tsp-data/user_data/assistant.db`。

## 9. 已知限制与后续

1. 记忆只有 API，没有前端查看/删除入口；P1 再补设置页。
2. 会话列表一次返回完整 payload，含图表时响应可能偏大；P1 可增加摘要列表 + 按需拉取正文。
3. 服务端会话默认保留 20 个，未做归档/导出；P1 增加归档策略。
4. 能力位已定义，但可转债、消息面、模拟盘、监控、缠论等工具尚未接入；P1 按菜单补齐。
5. 本地旧 key 只有登出时清除，未在初始化时主动删除；因为它不再被读取，不会造成跨账号展示，但会继续占用少量浏览器存储。
6. 浏览器双账号验收已于 2026-12-14 用 free 测试账号补完；Pro 账号能力位仍建议内测前再点验一次。
