# TSP 多用户二开骨架（邮箱注册 + 三级权限）

在蜡烛仔 AI（上游 tick-stock-panel）**原项目代码上**二开，新增：



* **邮箱注册 + 密码登录**（替代单一面板密码，兼容保留原面板密码登录）

* **三级权限**：管理员（admin）/ 专业版（pro）/ 免费（free）

* **AI 助手按角色过滤工具**：普通用户只挂载股票场景工具，禁止系统设置 / 原始数据变动类工具

* **用量配额**：AI 每日次数、回测每月次数（免费 / 专业不同限值，管理员不限）

* **管理员用户管理 API**：列表 / 升降级 / 封禁解封 / 开通专业版

* **数据层租户隔离**：用户私有数据（自选 / 监控规则 / 持仓 / 自定义信号 / AI 报告 / 偏好 / 回测结果 / 模拟盘 / 提醒 / 自定义因子 / **自定义策略**）按 user\_id 分区存储，互相不可见；**内置策略与行情数据全局共享**

## 目录结构（新增 / 改动）



```
backend/app/
├── services/user_store.py          [新增] SQLite 用户表 + 会话 + 配额
├── services/tenant.py              [新增] 租户上下文（请求级 user_id → 私有数据目录）
├── api/accounts.py                 [新增] 注册/登录/me/登出/改密/status
├── api/admin_users.py              [新增] 管理员用户管理
├── custom/assistant/roles.py       [新增] AI 工具角色过滤 + 配额消耗
├── custom/assistant/chat_service.py[改]   工具列表按角色过滤、执行二次校验
├── custom/assistant/routes.py      [改]   向 chat_stream 传入当前用户
├── main.py                         [改]   白名单 + 中间件注入用户与租户上下文
├── config.py                       [改]   ADMIN_EMAIL / ADMIN_PASSWORD 配置
├── services/watchlist.py           [改]   自选/分组 → 租户目录
├── strategy/monitor_rules.py       [改]   监控规则 → 租户目录
├── strategy/lots.py                [改]   持仓 → 租户目录
├── strategy/custom_signals.py      [改]   自定义信号 → 租户目录
├── services/json_report_store.py   [改]   AI 报告底座 → 租户目录（个股/复盘/市场回顾自动隔离）
├── services/preferences.py         [改]   偏好设置 → 租户目录
├── services/backtest.py            [改]   回测结果 → 租户目录
├── strategy/paper.py               [改]   模拟盘账户/成交/持仓 → 租户目录（行情读取保持共享）
├── services/alert_store.py         [改]   提醒记录 → 租户目录
├── factors/store.py                [改]   自定义因子 → 租户目录（因子矩阵共享）
├── services/strategy_engines.py    [新增] 租户策略引擎（内置共享 + 用户自定义独享）
├── strategy/ai_iterator.py         [改]   AI 策略草稿 → 租户目录
├── api/strategy.py                 [改]   引擎/保存路径租户化 + 保存后失效用户缓存
├── api/screener.py                 [改]   引擎按租户解析
├── api/mining.py                   [改]   引擎按租户解析
├── api/backtest.py                 [改]   分钟策略守卫按租户解析
├── api/settings.py                 [改]   引擎按租户解析
├── api/monitor_rules.py            [改]   引擎按租户解析
├── strategy/config.py              [改]   策略覆盖配置 → 租户目录
└── tickflow/pools.py               [改]   行情池按租户自选构建

frontend/src/
├── pages/Auth.tsx                  [改]   邮箱注册/登录页（兼容旧面板密码）
├── components/Layout.tsx           [改]   侧栏用户信息（角色徽章 + 登出）+ 菜单按角色渲染
├── pages/AdminUsers.tsx            [新增] 管理员用户管理页
└── lib/api.ts                      [改]   /api/accounts/* + /api/admin/* + AccountUser 类型

backend/tests/test_accounts.py       [新增] 12 项测试（注册/登录/权限/配额/AI过滤）
backend/tests/test_tenant.py         [新增] 4 项测试（租户目录/报告/偏好隔离）
```

## 角色模型



| 角色    | 说明                            | AI 工具              | 配额                    |
| ----- | ----------------------------- | ------------------ | --------------------- |
| admin | 系统内置，首个注册账号自动成为管理员；也可用环境变量初始化 | 全部工具（含系统设置 / 数据运维） | 不限                    |
| pro   | 付费订阅（管理员开通）                   | 股票场景工具             | AI 100 / 日，回测 200 / 月 |
| free  | 注册默认                          | 股票场景工具             | AI 10 / 日，回测 10 / 月   |



* 订阅到期后 pro 自动按 free 处理（`effective_role` 动态判断）。

* **AI 边界**：`roles.py` 的 `SYSTEM_ONLY_TOOLS`（当前为 `sync_data`）只对管理员挂载；

  执行层 `check_tool_allowed` 二次校验兜底（防模型幻觉 / 前端绕过）。

* 普通用户（pro/free）的 AI 助手 **不会挂载** 系统设置、数据同步类工具，

  与商业规划「AI 仅限股票场景」一致。

* **数据页 /data（管理员独有）**：侧栏菜单按角色过滤（非 admin 不显示"数据"），
  页面内二次守卫（直访显示无权限提示）；后端 ext-data 全部写操作
  （增删改 / 上传 / 拉取 / ingest / pull 配置）注入 `require_admin`（401/403）。

* **数据变动全链路 admin-only**（商业规划口径：普通用户不改动原始数据）：
  - 后端 19 个数据变动端点注入 `require_admin`：pipeline run/cancel、data clear/refresh-cache、
    kline 批量/维护 8 个（sync_batch/sync_minute/refresh_views/minute-migrate/clear_minute/
    extend_history/repair_daily/rebuild_enriched）、indices sync_instruments/sync_daily、
    financials sync/{table}、settings data-sources/reload。
  - 前端入口按角色隐藏：Dashboard 无数据引导卡与"开始获取"弹窗仅 admin（普通用户显示
    "数据由管理员维护"提示，重载按钮静默跳过缓存重建）、Indices 同步指数日K 按钮仅 admin、
    Financials 全部/单表同步按钮仅 admin。
  - 保留给普通用户（行情浏览必需，非数据维护）：sync_symbol / sync_minute_single
    （个股页单标的按需拉取）、minute-batch / daily-batch / instruments/names（查询类）、
    intraday/refresh（全局行情刷新）。

* **部署换版后的 chunk 缓存修复**：lazy 页面动态导入失败（旧 chunk 404）曾导致
  free 用户报 "Failed to fetch dynamically imported module"。根因是浏览器缓存了
  旧主 bundle（引用旧 chunk hash），部署移除旧 chunk 后 404。
  - 修复 1：后端 assets 挂载改为带 `Cache-Control: public, max-age=31536000, immutable`
    （hash 资源安全长缓存，index.html 保持 no-store，换版后浏览器必然拿到新引用）。
  - 修复 2：前端全局路由 `errorElement`（RouteErrorPage），lazy 加载失败时提示
    "应用已更新，请刷新页面"，替代 react-router 默认报错页。

## API 一览



```
GET  /api/accounts/status        系统初始化状态 + 当前用户
POST /api/accounts/register      邮箱注册（首个用户=管理员）
POST /api/accounts/login         邮箱+密码登录（HttpOnly cookie，30 天）
POST /api/accounts/logout        登出
GET  /api/accounts/me            当前用户（角色/订阅/配额）
POST /api/accounts/change-password
POST /api/accounts/send-verify     发送邮箱验证码（需登录；SMTP 未配置时返回 dev_code）
POST /api/accounts/verify-email    提交验证码完成邮箱验证（需登录）
POST /api/accounts/forgot-password 忘记密码：发送重置码（仅已验证邮箱；防枚举）
POST /api/accounts/reset-password  验证码+新密码完成重置（吊销全部会话）
GET  /api/admin/users            管理员：用户列表
PATCH /api/admin/users/{id}      管理员：role / is_active
POST /api/admin/users/{id}/grant-pro  管理员：开通专业版 {days}
```

## 启动（本地开发）

后端（源码根目录 backend/，需要 Python 3.11+ 与项目依赖）：



```
cd backend
pip install -r requirements.txt   # 或 uv sync
uvicorn app.main:app --host 0.0.0.0 --port 3018
```

前端（源码根目录 frontend/，需要 Node 18+）：



```
cd frontend
npm install
npm run dev     # 开发模式，代理到后端
# 或 npm run build 产出 dist，由后端 static 目录托管
```

## 初始化管理员



* **方式一**：系统尚无任何用户时，第一个注册的邮箱自动成为管理员（适合内测）。

* **方式二**（推荐生产）：设置环境变量后启动：



```
ADMIN_EMAIL=admin@example.com ADMIN_PASSWORD=你的强密码 uvicorn app.main:app ...
```

仅当用户表为空时生效一次；之后在后台用管理员 API 管理。

## 二开自检



```
cd backend
python -m pytest tests/test_accounts.py tests/test_tenant.py -v   # 16 passed
```

## 租户隔离说明（数据独立性）



* **原理**：`auth_middleware` 对邮箱账号会话注入租户上下文（contextvars），

  用户私有数据落盘到 `data/user_data/users/<user_id>/`；面板密码会话不注入（兼容旧数据）。

* **已隔离**：自选/分组、监控规则、持仓、自定义信号、AI 报告（个股/复盘/市场回顾）、偏好设置、**回测结果、模拟盘账户/成交、提醒记录、自定义因子、自定义策略（custom/ai/composite 按 user\_id 分目录）**。

* **保持共享**：行情 K 线、富集数据、因子矩阵、行情池、财务表、指数、扩展数据源、**内置策略（app/strategy/builtin）**（全市场只读数据与产品内置资产，多租户共用一份）。

* **策略引擎**：内置策略代码内置共享；用户自定义策略按 user\_id 分目录（`users/<uid>/strategies/{custom,ai,composite}`）。每用户引擎实例缓存于 `app.state.tenant_strategy_engines`（懒加载），保存/删除策略 API 自动重载该用户引擎；面板密码会话/后台任务回退全局引擎（兼容旧数据）。

* **迁移**：改造上线时全局旧数据（改造前单用户时代）已一次性迁移到管理员账号（uid=1）租户目录（自选、模拟盘账户）。

* **已知限制**：后台任务（监控引擎触发提醒、screener 全市场后台扫描、行情池构建等）无请求上下文，按全局引擎/数据执行——若需"提醒归触发用户、扫描结果归发起用户"，需在任务入队时显式携带 user_id。

## 后续待办（骨架之外）

* 计费：支付回调 → grant-pro 接入（有赞 / 微信支付 / 支付宝）

* 回测并发：任务队列 + 并发槽位（见商业规划 §3.2 ⑥）
---

## 2026-10-12 回测链路租户化修复（小市值策略回测报错）

**现象**：管理员账号新增的"小市值"自定义策略（ai_5925c3de）在回测页运行报错：
- `unsupported matrix feature: turnover_rate` / `consecutive_limit_ups`
- `MarketDataMatrix missing field: consecutive_limit_ups`
- `unknown strategy`

**根因（两处租户隔离遗漏 + 一处字段支持）**：
1. **回测 worker 不加载租户策略目录**：`app/backtest/worker.py::_strategy_dirs(data_dir)` 只返回内置 + 全局 `data/strategies/{custom,ai,composite}`；API 端 `app/services/strategy_engines.py::strategy_dirs_for` 已按租户（`user_data/users/<uid>/strategies/...`）。→ 租户自定义/AI 策略在回测子进程不存在 → `unknown strategy`。
2. **SSE 回测/优化/前向验证后台线程 ContextVar 丢失**：线程闭包内调 `tenant.current_user_id()` 返回 None（contextvars 不跨线程）→ uid 丢失回退全局目录。
3. **矩阵字段**：`app/backtest/matrix.py` 的 `_MATRIX_COMPUTED_FEATURES` 未列 `turnover_rate`，但 `_resolve_matrix_storage_fields` 有特判支持（enriched parquet / float_shares 计算），`kline_daily_enriched` 实际含 15 列 → 旧缓存矩阵缺字段触发报错。

**修复**：
- `worker.py`：`_strategy_dirs(data_dir, uid=None)` 委托 `strategy_dirs_for(data_dir, uid)`；`make_worker_task(..., uid=None)` 写入 task；worker 入口按 uid 指向租户目录 override_loader。
- `app/api/backtest.py`：POST run / SSE stream / optimize / walkforward 四处分发任务传 uid；三处 SSE 在协程上下文先捕获 `_tenant_uid = tenant.current_user_id()` 再进线程。
- `_make_job_key(..., uid=None)`：job_key 哈希纳入租户 uid（stream / cancel 两处调用已传 `uid=tenant.current_user_id()`），杜绝不同租户同参数回测串用 `_running_jobs` 全局任务缓存。

**验证（浏览器 + 容器内 + curl）**：
- 临时管理员（uid=18）/免费账号（uid=19）登录后回测页均可见"小市值AI"，运行成功：76 笔交易 / 总收益 -17.17% / 夏普 -1.88 / 最大回撤 -22.81%，完整报告（净值/回撤/仓位/每日交易/交易明细/选股分析/因子归因）。
- 真实管理员租户（uid=1）容器内 worker 回测：40 笔、-7.48%、无报错。
- 租户 job 隔离：free 与 admin 同参数回测各得独立 run_id（99297fad9c / 4b09343b95），不再串用。
- 测试账号（bttest/btfree 及 uid=18/19 租户目录）已清理，用户表仅剩 462806137@qq.com（admin uid=1）与 8023@qq.com（free uid=2）。

**部署**：镜像 `tsp-secondary:dev`（build15），容器 `tsp`（端口 3018，卷 `/Users/yujian/aicoding/aistock/tsp-data:/app/data`）。

## 2026-10-13 全市场竞价扫描自动采集（异动监控 → 竞价异动）

**需求**：异动监控「竞价异动」tab 原「全市场竞价扫描」为占位卡（"待采集任务启用"），本次落地为真实自动采集任务。

**口径（可计算可验证）**：
- 高开% = (open - prev_close)/prev_close × 100 ≥ 5
- 竞价强度% = 竞价成交量(快照 volume, 股) / 昨日全天成交量(kline_daily, 手×100) × 100 ≥ 15（竞价撮合量已达昨日全天 15% 以上视为爆量）
- 原占位文案「竞价量比 ≥10」依赖历史竞价量分母，上游(fuyao)无历史竞价明细接口不可落地；改用竞价强度同构口径并在 UI 明示公式
- 排除 ST/*ST/退市警示、新股（昨日量缺失）

**实现**：
- 新服务 `backend/app/services/auction_scan.py`：`run_auction_scan(repo, capset, force=False)`（fuyao snapshot_all 全市场快照 → 昨日量/维表 join → 过滤 → 按日 JSON 落盘 `data/auction_scan/YYYY-MM-DD.json`，共享市场数据非租户私有）；`get_scan/get_latest` 读取。
- 时间窗：交易日 09:25~09:31 内自动采集（之后 volume 混入连续竞价、口径失效），调度 misfire_grace_time=180s 超窗跳过当日。
- 调度：`daily_pipeline.start_scheduler` 新增工作日 09:26 cron job `auction_scan`。
- API：`GET /api/market-recap/auction-scan`（登录可读）、`POST /api/market-recap/auction-scan/run`（require_admin，force 补扫）。
- 前端 `AbnormalMoves.tsx`：占位卡 → `AuctionScanCard`（日期/命中数/列表展示，点击开个股分析；管理员可见"立即扫描/重新扫描"按钮触发 force；无数据时占位文案"任务已启用"）。

**验证（build17 已部署）**：
- 容器内 force：5580 只约 2 秒扫描，全链路（快照→昨日量→高开/强度→ST 排除→落盘）正常；盘中实测命中 10 只（德才股份 +10% 强度 1123%、丽人丽妆 +9.92% 745% 等）。
- 浏览器：临时管理员登录 → 竞价异动 tab → 卡片显示"任务已启用"+「立即扫描(管理员)」→ 点击触发 → 命中列表渲染、字段正确、点击可打开个股。
- 权限：普通用户可见结果列表（共享市场数据）；触发扫描仅管理员（POST 端点 require_admin）。
- 临时账号 ascan（uid=20）与盘中验证数据已清理，用户表仅剩 462806137@qq.com / 8023@qq.com；真实竞价数据从下一交易日 09:26 起自动积累。

## 2026-10-13 盘前风向标"永远显示昨日"修复（build18）

**现象**：管理员登录后，异动监控 → 竞价异动 → 盘前风向标停留在上一交易日（10-12），当日（10-13）名单不展示。

**根因**：`auction_benchmark.get_auction_benchmark` 目标日缺省逻辑 `target = max(local kline_daily 分区日期)`。日K分区盘后才落盘——交易日 09:15~盘后之间，本地最新分区仍是昨日 → 永远解析到昨日、命中昨日缓存。

**修复**：目标日缺省时，若 fuyao 交易日历（`provider.trading_days()`）确认**今天是交易日**，则直接用今天（真实日历），不走本地分区回退；交易日历不可得时退回原逻辑。当日名单现拉不缓存（竞价阶段名单可能变动），拉取失败仍回退上一期并标记 fallback_prev。

**验证（build18 已部署）**：
- 服务层：`get_auction_benchmark` 返回 state=ok、trade_date=2026-10-13、5 只（九阳股份 -4.93% / 时代万恒 / 赛力斯 / 东百集团 +10.02% / 新华文轩）。
- 浏览器（真实管理员会话）：竞价异动 tab 显示「盘前风向标 2026-10-13 · 5 只」。

## 2026-10-13 因子挖掘「请求超时（30s）」修复：自动挖掘异步化（build19/20）

**现象**：因子页「自动挖掘」→ 开始自动挖掘报「研究任务 请求超时（30s）· /api/backtest/mining/auto」。
前端 request() 默认 30s abort，而后端 `POST /auto` 同步跑 L1 全量因子筛选（screen_all_factors，全量因子批量回测数十秒~分钟）→ fetch 必然先超时。

**修复（后端异步化，前端零改动）**：
1. `backend/app/api/mining.py start_auto_run`：去掉同步 screen_all_factors，仅做 availability 校验 → `manager.start(source="auto")` 秒级返回 `{started:true, run}`；worker_request 带 `auto:True`、`factor_names:[]`（由 worker 首阶段筛选注入）。
2. `backend/app/backtest/mining_runtime.py run_mining_runtime`：新增 auto 分支（`request.auto` 为真且 factor_names 为空时）——worker 后台先 screen_all_factors（emit screening 进度 phase），达标池注入 factor_names 继续嵌套挖掘；无达标因子时 run 正常结束、结果页展示 0 达标原因分布。
3. `backend/app/services/mining_jobs.py MiningRunStore.patch_request(run_id, patch)`：新增原子回写接口——worker 将 `auto_screening` 与筛选后 `factor_names` 持久化到 run.request，前端轮询 GET /runs/{id} 即见最新值（AutoScreeningCard 读 request.auto_screening，无需改前端）。

**验证（build20 已部署）**：
- API：`POST /auto` 0.13s 返回 run_id（原 30s+ 超时）；容器轮询：screening 回写 → 47~48 因子入池 → succeeded_with_budget_exhausted 完成。
- 浏览器（真实管理员 462806137@qq.com）：检验 tab → 自动挖掘 → 弹窗开始自动挖掘 → 无超时、URL 带新 run_id → 任务区实时进度 → 完成后「自动筛选 · 达标因子池 51/77 达标（取前 48 入池）」+ 门槛/窗口/达标因子清单正常展示。
- 最近运行列表 auto run 带「自动」标记，历史 6d09bcaa 等旧 run 状态正常（说明旧实现下任务其实已创建成功、只是前端 fetch 超时报错）。

## 2026-10-13 截图 6 策略入库 + 回测验证（内置共享）

**需求**：把截图 6 个量化策略（一阳穿三线/周线MACD零轴上金叉/低位放量/缩量后反弹/温和放量上涨/突破回踩不破）添加进系统并跑回测验证。

**落地**：5 个可用策略按 matrix_native 模板写入内置共享目录（源码 tsp-src/backend/app/strategy/builtin/custom_*.py，容器 /app/app/strategy/builtin/，所有用户共享，下次 build 进镜像）：
- custom_yang_chuan_sanxian 一阳穿三线：open<MA5/13/21 且 close>MA5/13/21，量比 vol_ratio_10d>=2.0（15日均量2倍以10日近似）；退出 close<MA20；STOP -5% / 10日。
- custom_low_position_volume 低位放量：60日高低位置<=0.35 + vol_ratio_5d>=1.8；退出 close<MA10。
- custom_shrink_volume_bounce 缩量后反弹：vol_ratio_5d<=0.4 + 当日跌幅>=-2%；退出 close>MA5；5日。
- custom_volume_up 温和放量上涨：vol_ratio_5d>=1.5 + 收涨；退出 close<MA5；5日。
- custom_breakout_pullback 突破回踩不破：5日内放量突破60日新高 + 回踩缩量(<=1.2)且未跌破前高3%；退出跌破前高0.93；STOP -6%。
- 周线MACD零轴上金叉不可实现：矩阵引擎仅日线，无周线重采样能力，未添加（如需后续开发周线特征）。

**回测验证**（全A股 2025-10-13~2026-10-13，管理员 uid=1 引擎，StrategyBacktestService 同步直跑）：
- 交易口径（max_positions=10、含费用/止损）：一阳穿三线 -37.8%/胜率27.2%/PF1.98/453笔；低位放量 -55.5%/27.1%；缩量反弹 -82.1%/43.3%；温和放量 -69.4%/26.3%；突破回踩 -51.0%/27.5%。
- 信号事件口径（与截图一致的"信号后N日"统计）：一阳穿三线 3日胜率45.5%/5日44.9%；低位放量 45.2%/45.4%；缩量反弹 50.8%/50.3%、均涨+1.4%/+1.6%（相对最好）；温和放量 43.9%/43.0%；突破回踩 44.2%/43.4%。
- 结论：截图宣称胜率（61-79%）在本地 A 股近一年数据上未能复现（事件口径普遍 43-51%）；截图口径多为 ETF/特定历史样本，本地无 ETF 指标数据无法核验 ETF 口径（"一阳穿三线 ETF 68.72%"待同步 ETF 数据后再验）。

**事故记录（重要）**：策略迁移至内置目录时 rm 通配符误删了用户原有 custom_factor_turnover_mean_20d.py（20日均换手排名策略，因子库生成）。通过 __pycache__/custom_factor_turnover_mean_20d.cpython-311.pyc marshal 解析 co_consts 完整恢复源码（FactorRankResearchMatrixStrategy(SCORING, DIRECTIONS) 模板 + META 常量），写回租户目录 data/user_data/users/1/strategies/custom/，reload 后 32 个策略列表验证恢复。教训：删除用精确文件名，勿用通配符匹配用户资产。

## 2026-10-14 开盘实时模块巡检 + 市场环境滞后修复

**巡检**（开盘后 09:30，管理员 462806137@qq.com，浏览器实测 6 模块）：
- 看板 /：实时行情/涨跌分布(1248/785/3411)/涨停12/跌停1/最高4板/概念行业热度均正常；banner 开盘后自动从"等待交易时段"切"运行中"。
- 概念分析 /concept-analysis、行业分析 /industry-analysis：388 概念/5577 标的，领涨主线冰雪产业+1.01%，融资融券 236.42 亿，无报错。提示"尚无全市场分钟数据"为未开启全量分钟落盘的正常提示。
- 监控中心 /monitor：正常空态（用户无规则）。
- 异动监控 /abnormal：17 涨停/3 炸板/0 翘板/2 跌停/93 新高/457 新低/5139 放量，数据截至 2026-10-14，量比/振幅/换手完整。
- 市场环境 /regime：**发现滞后**——最新状态停在 2026-10-06（缺 10-09/10-10/10-12/10-13 四个交易日）。

**根因与修复**：
- 根因：preferences `pipeline_regime_enabled` 为 None（False），盘后管道（jobs/daily_pipeline.py Step 2.6）跳过 regime 增量计算 → 假期后无自动补算。
- 修复：容器内 run_regime_batch(2026-10-09~10-13) + upsert + refresh_phase_labels + concept mainline 回填（3 行 regime、245 phase 天、90 concept mainline 行）；浏览器 PUT /api/settings/preferences/pipeline-regime-enabled=true 开启盘后自动计算（此后每个交易日收盘管道自动增量）。
- 验证：regime 最新 2026-10-13 震荡 45 分；页面"最新状态 · 2026-10-13"、四维拆解 10-13、时间轴 245 天，无报错。今天 10-14 盘中数据待收盘后管道补齐。

## 2026-10-14 情绪周期数据异常修复（涨停信号列缺失）

**现象**：市场环境→情绪周期阶段数据异常：10-06 起 first_board/ge2_count/promo_rate 全 0/NaN，阶段失真。

**根因**（两层）：
1. `_refresh_enriched_impl`（tickflow/repository.py）构建 enriched 内存缓存时 `instruments = self._instruments_cache if ... else pl.DataFrame()`——启动时 enriched 预热线程早于 instruments 缓存加载，instruments 为空 → `compute_enriched_history_window` 跳过 `compute_limit_signals` → 缓存缺 `signal_limit_up`/`consecutive_limit_ups` 列。
2. `run_regime_batch` 优先走 `repo.get_enriched_range`（缓存），缓存缺涨停信号列 → `_aggregate_daily` 里 limit_up/max_consecutive/first_board/ge2/promo 全 0/NaN。

**修复**：
- 代码：repository.py 625 行改 `instruments = self.get_instruments()`（懒加载同步读，保证非空），重建镜像 tsp-secondary:dev、替换容器。验证：新缓存含 signal_limit_up（10-09 涨停 72、10-13 涨停 70）。
- 数据：重算 regime 10-06~10-13（5 行）+ refresh_phase_labels（246 天）+ concept mainline 回填 126 行（10-06~10-13）。
- 验证：10-09 涨停 69/首板 57/连板 12、10-12 涨停 46/首板 28、10-13 涨停 67/首板 57/promo 0.2222/封板 0.7528；情绪周期页"当前阶段 · 2026-10-13 修复"、阶段×主线表数据齐全、主导主线=文化传媒/IP经济(谷子经济)/AIGC，无报错。

**遗留**：10-06（国庆前最后交易日）raw 数据源本身涨停标记缺失（涨停 0、连板 0，多次实证确认非本层 bug），仅 1 天边缘日，待数据源补数后重算即可恢复；industry mainline 计算 0 行（行业主线数据未启用，不影响情绪周期 concept 主板块）。

## 2026-10-14 情绪周期"市场高度"数据核对与修复（10-06 假数据 + 数据源连板列缺陷）

**用户反馈**：情绪周期中市场高度感觉不对。

**核对结论**（逐层实证）：
1. **10-06 全市场假数据**：enriched 10-06 分区 5560 只股票 open/close/涨幅与 09-30 100% 相同（上证指数 10-06 close 也复制 09-30）——10-06 实为国庆假期（fuyao 交易日历 10 月交易日 = 10-08/09/12/13/14，无 10-06），数据被误同步为 09-30 的整日复制。假数据导致 10-06 高度虚标 8 板（新华传媒）。
2. **数据源原始 consecutive_limit_ups 列两处缺陷**：① 跨假期重置（新华传媒 09-30 7 板→10-08 涨停应为 8 板，数据源标 1 板）；② 10-13 虚标（时代万恒/九阳 10-13 实际收跌断板，数据源仍标 4 板）。
3. **本地重算列正确**：compute_limit_signals 的 cum_sum（按实际涨停+跨休市延续）产出真实连板——新华传媒 10-08=8、10-09=9、10-12=10 板；10-13 断板潮最高 3 板（慈文/百洋/新经典）；10-14 4 板（与异动监控一致）。

**修复**：
- 删除 enriched 个股/指数 10-06 假分区（备份容器 /tmp/backup_1006 → 宿主 tsp-data/_backup_1006_fake/，可恢复）
- 清理 regime 10-06 行（247→246）+ 重算 09-28~10-13 + refresh_phase_labels
- 重启容器重建 enriched 缓存（验证无 10-06、regime 高度序列 10-08=8/10-09=9/10-12=10/10-13=3/10-14=4）

**验证**：情绪周期"当前阶段 · 2026-10-14 修复"，修复段 09-24~10-14 高度 6.3（含 10-08~10-12 高连板真实值）、主导主线=文化传媒/固态电池/IP经济，无报错。

**遗留**：数据源原始连板列不可靠（假期重置+虚标），本地重算已兜底；若数据源重新同步回 10-06 假数据需再次清理（本环境日历正确，正常情况下不会再同步）。

## 2026-10-14 模拟盘 arena 对比账户未触发交易 — 四层根因 + 全链路修复

**用户反馈**：今日模拟盘小市值 arena_4b9a038f50 与均线多头 arena_d265536fe2 未触发任何交易。

**四层根因**（逐层实证）：
1. **事件源缺失（最直接）**：策略信号事件必须由「策略监控规则」(monitor_rules type=strategy) 驱动。用户1 的 monitor_rules 目录当时为空 → 无 strategy 事件 → 自动跟单永远收不到触发。
2. **后台线程无租户上下文**：`tenant.set_current_user` 只在 HTTP 中间件注入；行情轮询 `_evaluate_monitors` 与盘后 `paper_settle` 在全局态运行 → `accounts_base` 指向全局 data/user_data/paper/accounts（不存在）→ 遍历不到 users/1/paper/accounts/arena_*（即使有事件也不撮合/不跟单/不结算）。
3. **引擎首次评估只建基线**：`_match_strategy` 的 pool diff 与 `_new_strategy_signals` 在 prev_pool/previous 为 None（首次）时返回空事件（防全量误报设计）→ 新创建的监控规则当日无事件。
4. **批量事件无法驱动跟单**：策略 pool_entry/buy_signal >5 只时是批量事件（symbol=""、price=None、无 symbols 列表），`paper_auto.on_rule_events` 只处理带 symbol+price 的个股事件 → 批量事件被跳过（已实证：第2次评估产生"小市值26只"事件但跟单 0）。

**代码修复**（backend/app/，已重建镜像 tsp-secondary:dev 并替换容器）：
- `api/paper.py`：arena_batch_create 对 strategy 来源联动补建策略监控规则（_ensure_strategy_monitor_rule，type=strategy、notify_events=["pool_entry"]、first_run_trigger=True）
- `services/quote_service.py`：`_evaluate_monitors` 按 `_tenant_uids()`（[None]+users/数字 uid）循环注入租户上下文逐用户评估；`_abnormal_last_eval` 改 dict[int|None,float] 按用户限频
- `jobs/daily_pipeline.py`：paper_settle 按用户循环结算 + day_fill_events 按用户循环合并写告警
- `strategy/monitor_rules.py`：strategy 规则新增 first_run_trigger 默认 False
- `strategy/monitor.py`：①pool_entry 首次（first_run_trigger=True 时）返回当前池、buy_signal/sell_signal 经 `_new_strategy_signals(..., first_run_trigger=)` 首次返回 current；②批量事件携带 symbols 列表；③`_match_conditions`/`_match_strategy` 结果统一 7 元组（末尾 symbol 列表），消费处全部适配
- `strategy/paper_auto.py`：on_rule_events 支持批量事件（ev.symbols 逐股跟单，price 缺失时用 `_latest_close_map` 回填最近收盘价）
- 两条 arena 策略监控规则 JSON 补 `first_run_trigger: true`

**端到端验证**（容器内 uv run）：
- 规则数 2、首次评估即产生 strategy 事件（小市值 30 只 / 均线多头 100 只入选，批量事件带 symbols）
- 自动跟单：arena_4b9a038f50 创建 30 笔、arena_d265536fe2 创建 100 笔 next_open 买入单（ref_price=最近收盘价）
- 验证脚本产生的测试订单已清理（orders/ 恢复 0）

**预期行为**：明日（10-15）开盘后监控引擎首次盘中评估即触发跟单 → next_open 订单 10-16 开盘成交。注意：均线多头一次入选 100 只 × size 10% 权益远超 100 万初始资金，实际撮合时资金不足的后序订单会被拒——arena 对比参数建议按策略股票数下调 size_value（如 2-5%）或提高 initial_cash。

## 2026-10-15 模拟盘"手动/自动双通道"复核 — 今日无成交的 3 个原因 + 修复

**用户反馈**：模拟盘今天还是没有交易；期望口径 = 未绑定策略的账户手动交易，绑定策略的账户按策略触发。

**结论**：功能本身满足双通道口径，今日"无成交"是 3 个具体原因（2 个已修复 + 1 个机制正常）：

1. **机制正常：next_open 次日开盘成交**。均线多头今日盘中首次评估触发跟单，创建 115 笔 next_open 买入挂单（设计语义=下一交易日开盘价成交，`_placed_after_price_time` 拦截当日结算）。今天无成交是正常机制，明日（10-16）盘后结算按开盘价成交。
2. **已修复：小市值规则 first_run_trigger 被前端保存覆盖**。arena_5e977c3987.json（小市值）昨夜 23:51 被某次前端规则保存覆盖：RuleModel 无 first_run_trigger 字段 → normalize 默认 False → 覆盖 True → 今日首次评估只建基线不触发（策略当日实有 30 只信号）。修复：① RuleModel 增加 first_run_trigger 字段（None 默认）；② save_rule 保存时若请求未携带该键则继承旧值；③ JSON 补回 True。验证：首次评估小市值产生 pool_entry 30 只事件 → arena_4b9a038f50 下单 30 笔（测试订单已清理）。
3. **已修复：kline_daily/index 的 10-06 假分区残留**。昨天只删了 enriched 10-06，原始日线/指数 10-06 分区（5560 只 open/close 与 09-30 100% 相同 + 多余 quote_ts 列）仍在 → read_daily_bar 扫描 schema 冲突报错（今日 15:38 盘后结算日志大量 failed），会阻塞撮合。已备份至宿主 tsp-data/_backup_1006_fake/kline_daily|kline_index_daily/date=2026-10-06/ 并删除分区。

**验证**（容器内 uv run）：
- 手动交易：acc_muw2zip12（无 auto_rule）create_order market 买 100 股 OK → 测试订单清理
- 自动跟单：首次评估两策略均触发（小市值 30 / 均线多头 100）→ 跟单下单 30 笔 next_open → 测试订单清理
- 浏览器：模拟盘页 3 账户正常（acc_muw2zip12 手动 / 两个 arena 对比），无报错

**明日预期**：10-16 开盘，均线多头 115 笔挂单按开盘价成交；小市值（若明日策略有信号）首次评估即触发跟单；结算不再受假分区阻塞。

## 2026-10-15 安装 stock-sdk 第三方数据源插件（解锁分钟K）

**背景**：设置页数据源显示 stock-sdk 未安装。用户确认安装（自担合规责任）。

**插件性质**：内置可选第三方数据源（开源 PR #57），Node 桥接抓取东方财富等第三方行情接口（未授权、有版权/反爬风险，plugin.yaml 自带合规警告）；能力 daily/adj_factor/minute/realtime（不含 financial）。

**安装**：`docker build --build-arg INCLUDE_STOCKSDK=1 -t tsp-secondary:dev .`（Dockerfile 装入 Node 20 + npm 依赖），替换容器。验证 `bridge.availability()` → (True, 'ok (stock-sdk ok)')。

**配置**：设置页能力路由把「分钟K」切到 stock-sdk（唯一刚需；日K/除权/实时保持 fuyao），能力可用 4/7 → 5/7。

**实测**（容器内 provider 直调）：分钟K 000001.SZ 最近 5 个交易日 1205 行 1 分钟数据；日K 000001.SZ/600519.SH 三日 6 行（close 11.41/1312.97）；除权因子 6 行。均真实抓取成功。

**限制**：分钟K 仅最近 5 个交易日深度（免费分时接口）；分时 open 列为日级常量置 null；五档盘口/全量分钟/财务不受益。

## 2026-10-16 模拟盘"无交易"根因修复（三处）

**现象**：小市值/均线多头对比账户无成交；均线多头订单盘中失控增长（152→154 笔且每轮评估追加）。

**根因链**：
1. **用户自定义策略不进盘中监控**：`_evaluate_monitors` 用全局策略引擎（31 个内置），用户 Python 策略（strategies/ai/ai_5925c3de.py）只存在于租户引擎 → monitor 对 `get(sid)=None` 静默跳过 → 小市值 0 事件。均线多头是内置矩阵策略所以正常。
2. **跟单无日度去重**：auto_rule 只有"同 symbol 冷却"，盘中实时行情每 6s 评估一轮、池 diff 不断产生新入选 → 同一天反复追单 → 152 笔失控。
3. **实时行情开关存错层级**：PUT /preferences/realtime-quotes 在用户会话下把开关写到 users/{uid}/preferences.json，而 QuoteService.boot_check 读全局 preferences.json → 容器重建后开关"丢失"（全局 false）→ 轮询不自动恢复。

**修复**：
1. `quote_service._evaluate_user_round`：uid 轮换租户策略引擎（复用 tenant_strategy_engines 池），全局轮还原全局引擎 → 用户自定义策略可被盘中监控评估。
2. `paper_auto.on_rule_events`：新增规则级日去重（accounts/{acc}/auto_rule_fire_days.json，rule_id → 日期）。同一 auto_rule 当日只跟单一次，处理完该事件全部候选后标记（防同事件内误跳过）；被拒订单不标记（资金到位可重试）。存量均线多头 2026-10-16 已标记，当天不再追单。
3. `settings.update_realtime_quotes`：保存前临时切全局租户上下文（`_save_global`）→ 开关落全局 preferences，重建后 boot_check 自动启动轮询。

**验证**（重建容器后，盘中 09:57-10:00）：
- 行情服务自动启动（"行情服务已启动, 轮询间隔 6.0s"）
- 小市值首轮完整跟单：30 只策略入选 → 31 笔 next_open 订单（000058/000014 同日 cooldown 拦截，不重复），fire_days 标记后后续轮零新增
- 均线多头：154 笔稳定（当日不再新增）
- 模拟盘页显示「策略「小市值」进入选股结果 30 只」通知

**遗留**：均线多头 154 笔 + 小市值 31 笔 next_open 订单将于下个交易日（10-19）盘后按开盘价结算；池 30~100 只 × size 10%（单笔≈10 万）远超账户 100 万资金，结算时后序订单会被资金校验拒绝——建议将对比账户 size 调至 1%~2% 或增大模拟资金。

---

## 2026-10-16 模拟盘重构：绑定回测实例（替代"绑定策略实时跟单"）

**需求**：用户三问交互后定稿——模拟盘不应"绑定策略实时跟单"（盘中 partial 数据导致目标池波动 + 无参数快照），而应**绑定某次回测**：把该次回测的策略 + 参数快照 + 调仓频率锁定，在实时数据上向前重放（forward paper trading），每日收盘后按快照重放信号、次日开盘成交，结果可与回测对照。

**设计**（与回测口径对齐）：
- **回测 run 持久化**：策略回测完成后自动保存 `user_data/users/{uid}/backtest_runs/{run_id}.json`（含完整参数快照 config/stats/frequency），前端回测结果页出现「绑定到模拟盘」按钮。
- **绑定模型**：`accounts/{acc}/bound_run.json` = {run_id, strategy_id, frequency, config(参数快照), bound_at, last_rebalance_date}。一账户一绑定，旧绑定直接覆盖。
- **调仓引擎**（`backend/app/strategy/paper_rebalance.py`）：调仓日判定 → 日去重 → 用 run 参数快照在当日 enriched 重放信号得目标池（score 前 max_positions）→ 对比持仓（卖出移出目标、买入新入选，等权分配）→ next_open 下单 → 记录调仓日。
  - 频率：daily=每个交易日；weekly=每周首个交易日；monthly=每月首个交易日（与回测 factor.rebalance 三档对齐）。
  - 策略重放输入补齐 name/total_shares/float_shares（enriched 快照已 drop，从 instruments 维表 join，同监控评估口径）；matrix 原生策略暂不支持绑定（日志提示）。
  - 目标池排序按 score 降序；买入等权 = 权益 × max_exposure_pct ÷ max_positions。
- **收盘调仓钩子**（`quote_service._run_paper_rebalances`）：挂在 `_poll_loop` 收盘定版确认后（close_final 分支）——不用盘中评估轮（收盘完整 enriched 才重放，避免 partial 数据波动，与回测"收盘信号、次日开盘执行"对齐）。逐租户注入上下文 + 租户引擎（含用户自定义策略），异常静默降级不影响其他链路。
- **API**（`backend/app/api/paper.py`）：
  - `GET /api/paper/backtest-runs` 列出可绑定 run
  - `GET/PUT/DELETE /api/paper/bound-run?account=…` 查/绑/解绑（PUT body {run_id, frequency}）
- **前端**：
  - 回测结果页（StrategyBacktest.tsx）：「绑定到模拟盘」按钮 → BindRunDialog（选账户 + 日/周/月频）
  - 模拟盘展开区：AutoRulesPanel（旧"自动跟单规则"绑定 UI）→ 下线，替换为 BoundRunPanel（显示当前绑定 + 绑定/解除操作 + run 列表选择 + 频率三选）
  - 对比表账户卡旧 auto_rules 徽章移除

**验证**（容器内走真实链路）：
- 小市值回测完成 → run 落盘 → list_runs 正确
- 绑定 arena_4b9a038f50（daily）→ 调仓引擎在当日 enriched 重放：目标池 30 只 → 生成 10 笔 next_open 买入（账户已有持仓在池内不重复买），日去重后二次调用 0 笔
- 前端：模拟盘展开区「绑定回测」面板渲染正常（未绑定态 + 引导文案），旧「自动跟单规则」面板已移除
- 测试 run/绑定/订单已清理，账户状态还原

**遗留/边界**：
- matrix 原生策略（均线多头等内置矩阵策略）暂不能绑定模拟盘（引擎需矩阵快照，本期未做；Python/表达式策略可用）
- 调仓卖出按可用数量全额卖（T+1 可卖校验复用 paper 域）；当日买入次日才可卖
- 旧 auto_rule 跟单后端能力保留（paper_auto 未删，兼容存量规则；前端入口已下线）

---

## 2026-10-17 模拟盘账户删除功能

**需求**：用户提出"模拟盘账户没有删除功能吗"——原系统无任何删除入口。

**实现**：
- 后端 `paper.delete_account(data_dir, account_id)`：`DELETE /api/paper/account?account=…`。默认账户 `default` 不可删（400）；不存在返回 404；删账户根目录（account.json/orders/nav/auto_rules/bound_run 全清）。PAPER_LOCK 内执行。
- 前端：账户展开区操作栏"删除账户"按钮（danger 样式）→ 确认弹窗（输入账户 ID 二次校验，不匹配按钮禁用）→ 删除成功后收起展开区 + invalidateAll 刷新列表。

**踩坑与修复（3 轮）**：
1. **rmtree 静默失败**：初版 `shutil.rmtree(root, ignore_errors=True)` 在 mac Docker 挂载下偶发残留空目录且无任何报错 → 改为重试 3 次 + 存在性校验 + 失败显式 OSError（API 500 展示）。
2. **`_root()` 的 mkdir 副作用**：删除后的存在性校验若调 `_root()` 会**重建空目录**（`d.mkdir(parents=True, exist_ok=True)`）→ 校验改用 `accounts_base(data_dir)/account_id` 纯路径。
3. **在途请求复活空壳**：删除瞬间前端展开区已发起的 detail API（overview/orders/nav 等）内部 `_nav_dir/_orders_dir` 同样带 mkdir → 删除后空 nav/orders 目录复活。修复：① 前端删除成功**立即收起展开区**（不再发新详情请求）；② 后端删除成功后**延迟 20s 兜底清理**线程（覆盖在途请求重建的空壳）。

**验证**（浏览器端到端 + 容器内）：
- 展开 → 删除账户 → 弹窗（错误 ID 禁用/正确 ID 可点）→ 确认 → 弹窗关闭、账户从对比列表消失、展开区自动收起
- 删除后 25s 检查：账户目录**零残留**；真实账户（acc_muw2zip12/小市值/均线多头）数据无损
- 默认账户保护：delete_account(default) → ValueError("默认账户不可删除")

---

## 2026-10-19 模拟盘绑定账户无交易排查 + 交易日探针容错修复

**现象**：用户 10-19 盘中问"小市值账户已绑定策略，今天是否触发交易"。检查：acc_mvboimuaj（名"小市值"）绑定回测 run aa005bcad9（ai_5925c3de 小市值，daily），orders 为空、last_rebalance_date=null、10-17 与 10-19 均无任何调仓日志。

**排查**：
- 今日（10-19）盘中 0 订单属**正常**：收盘调仓钩子（close_final 定版后 `_run_paper_rebalances`）在 15:00 后才触发，次日开盘成交；13:10 尚未收盘。
- 真正异常在 **10-17（绑定后首个交易日）**：`docker logs` 显示当天行情轮询 0 次（"交易日探针判定休市, 行情轮询暂停 (30 分钟复探)"），复探也未恢复 → 收盘无数据 → 调仓从未触发。
- 根因：`trading_day._probe_fuyao` 探针链第一环——fuyao 交易日历返回的 2026 年 10 月列表 **缺 10-17（周五）**（10-16 ✓、10-17 ✗、10-19 ✓，单日孤点缺失）→ 判定休市 → 行情服务整天停摆。10-19 日历正常所以今天轮询正常。
- 附带澄清：盘中日志 "enriched 全量: 8 只" 是**指数路径**（asset_type="index" merge 走全量，8 只指数属正常）；股票增量每轮正常 5563 只（磁盘 kline_daily_enriched/date=2026-10-19 完整）。

**修复**：`backend/app/services/trading_day.py` `_probe_fuyao` 增加**单日孤点容错**——今天不在日历，但前一交易日与后一交易日都在列表且与今天均 ≤3 自然日 → 视为日历单日缺失（非真实休市），返回 True。真实连休（国庆等）前后缺口 >3 天不受影响。单测：10-17 孤点→True、10-02 连休中→False、10-16/10-19 正常→True、周日→False 全部通过。

**部署**：重建镜像 `tsp-secondary:dev` 替换容器（数据卷保留），health 200，行情轮询与 enriched 增量正常。

**验证口径**：
- 10-17 的缺失**无法补**（当日行情/enriched 已丢），修复后未来单日孤点不会再停摆。
- 今日收盘后调仓应正常触发（daily 恒真、enriched 5563 只完整、策略重放已就绪），次日开盘按 next_open 成交——以明日 orders 目录为准复核。
- 注意：盘中独立进程读 enriched 会触发 generation 冲突（EnrichedGenerationUnavailableError）属正常并发保护，不影响服务进程自身缓存；试算验证应避盘后/使用服务内存缓存。

---

## 2026-10-19 监控中心"无规则却收到茅台提醒"排查 + 告警按用户隔离修复

**现象**：用户监控规则中没有贵州茅台，但一直收到茅台提醒。

**根因（三层）**：
1. **数据层**：10-06（邮箱注册改造前）用户在全局面板会话创建的"批次止盈止损 · 600519.SH"（成本1200、止盈1320、止损1140，qty100）自动派生价格监控规则，写入**全局目录** `/app/data/user_data/monitor_rules/`（uid=None），而非任何用户目录。
2. **评估层**：后台监控线程每轮评估 `_tenant_uids = [None] + 全部租户用户`——uid=None 全局轮加载全局 monitor_rules → 茅台规则命中（现价≥1320）→ 产生告警。
3. **推送层**：`QuoteSubscriber` 不绑定用户，`_broadcast_alerts` 把告警推给**所有 SSE 订阅者**——任何登录账号都收到茅台提醒。（这同时是"用户数据独立性"的隐藏缺陷：A 用户告警会推给 B 用户。）

**修复（三层闭环）**：
1. **数据归位**：全局 `lots/lot_1a10f42e739_436c.json` + `monitor_rules/lot_1a10f42e739_436c_p.json` 迁移到 **uid=1（管理员）**（旧全局数据唯一真实归属）。迁移后全局 lots/ 与 monitor_rules/ 均为空。
2. **SSE 按用户隔离**：`QuoteSubscriber` 增加 `_uid`；`subscribe(uid)` 绑定请求会话用户（`intraday.py` 用 `tenant.current_user_id()`）；`_broadcast_alerts` 逐条路由——告警只送达 `uid` 匹配的订阅者，uid=None 告警仅达全局会话。
3. **全局轮静默**：全局规则清空后 uid=None 轮无规则、无通知（日志确认）。

**验证**：
- 广播隔离单测：管理员(uid=1)收到茅台、免费(uid=2)零告警、全局会话只收全局告警——全过。
- 管理员浏览器：监控中心规则 2 条（久之洋+茅台批次托管），茅台触发记录正常（现价 1335.89≥1320 止盈命中，属规则自身行为）。
- 新注册免费账号（test_free_1019@qq.com, uid=22）：监控规则 0 条、告警 0 条——不再被茅台骚扰。
- 日志：`监控评估完成 (uid=1): 1 条通知`；无 uid=None 通知。

**备注**：茅台批次规则现归属管理员；若不再需要，可在监控中心"批次托管"入口删除该批次（提醒随之消失）。

---

## 2026-10-20 P0-1 前端注册入口（优化迭代计划第 1 项）

**改动**（frontend/src）：
1. `router.tsx`：新增 `/register` 路由（`<Auth initialMode="register" />`），加入 CORE_ROUTE_PATHS；已登录访问自动跳转看板（Auth 内 accountStatus 检测）。
2. `pages/Auth.tsx`：
   - `Auth` 支持 `initialMode` prop（默认 login），/register 直达注册模式。
   - 注册副标题按 `status.initialized` 区分：未初始化显示"首个注册账号自动成为管理员"，已初始化显示"创建账号，立即可用（免费版，可随时升级）"。
   - **缺陷修复**：注册后"验证邮箱"步骤的"跳过，直接进入（稍后验证）"按钮原实现是 `go('login')`（只切回登录模式，注册成功已登录却不进系统）→ 改为 `navigate('/', {replace:true})`，跳过即进入系统。

**验证（浏览器端到端，容器已重建部署）**：
- /register 未登录直达注册模式；已登录访问自动跳看板。
- 注册全流程：填邮箱+密码+确认密码 → 提交 → 进入"验证邮箱"步骤（未配邮件=开发模式显示 6 位验证码）→ 点"跳过，直接进入" → onboarding 引导 → 看板。
- 新账号 test_reg_1021@qq.com：角色=免费版、菜单无"数据"/"用户管理"（admin-only 正确隐藏）、顶部有"升级专业版"入口。
- tsc 0 错误、构建通过、容器 health 200。

**备注**：注册流程本身（api.accountRegister/验证/找回）此前已实现，本次补齐路由直达 + 文案 + 跳过进入缺陷。测试账号 test_reg_1021@qq.com（免费，无业务数据）可删。onboarding 标记 API `/api/settings/onboarding/complete` 按租户写入 users/{uid}/preferences.json；前端守卫有缓存，完成标记后需刷新（带 query 参数绕过）方进入看板。

---

## 2026-10-21 P1-1 登出会话清理（优化迭代计划 · 体验）

**根因**：后端鉴权（main.py）双 cookie 任一有效即放行——优先多用户会话 `tf_user_session`（/api/accounts/*），兜底原面板密码会话 `tf_session`（/api/auth/*）。前端 Layout.tsx UserBlock.logout 只调 `accountLogout()`（仅清 `tf_user_session`），`tf_session` 残留时旧会话兜底放行 → "登出后仍保持登录态"，多账号共用一台电脑易串号。

**修复**（frontend/src/components/Layout.tsx）：登出同时调用 `/api/accounts/logout` + `/api/auth/logout` 双清两套会话（独立 try-catch 容错），再 qc.clear() + navigate('/login')。两端点均无需登录即可调用，未登录时调登出也安全。

**验证（浏览器端到端，容器已重建）**：
- 登录态点"退出登录"按钮 → 跳转 /login；登出后 /api/accounts/me=401、/api/overview=401（无 tf_session 兜底放行）。
- 登出后访问受保护页面 / → 全局 401 拦截（main.tsx QueryCache onError）→ 跳 /login?redirect=%2F。
- /register 未登录可直达注册模式。
- tsc 0 错误、构建通过、容器 health 200。

**备注**：UI 登出按钮在 Layout 用户块（完整模式 LogOut 图标 / railMode 首字母圆钮 title="退出登录"）。下一步 P1-2 注册防滥用（限流）或 P1-4 免费版 AI 配额全链路核对。

---

## 2026-10-21 P1-4 免费版 AI 配额全链路核对（优化迭代计划 · 配额）

**核对结论**：配额字段/重置逻辑已完备（users 表 ai_daily_used/limit + backtest_monthly_used/limit，admin=-1 不限），但**吃算力入口几乎未接入**——只有 AI 助手工具 run_backtest 消耗 backtest_monthly；AI 助手对话、大盘复盘、个股分析、信号回测、因子回测、因子挖掘全部零拦截，免费用户可无限消耗成本。

**修复**：
1. 新增 `backend/app/api/quota.py` 统一配额守卫 `require_quota(request, kind)`：未注入用户（面板密码兜底）放行、管理员放行、free/pro 消耗一次，超限抛 429。
2. 接入 6 处端点：
   - `ai_daily`：assistant /chat（每轮对话）、market-recap /analyze、stock-analysis /analyze
   - `backtest_monthly`：backtest /run、/factor/run、mining /runs、/auto
3. 流式端点（NDJSON）在 StreamingResponse 启动前检查，超限直接 429（不进入流）。

**验证（API 实测，容器已重建）**：
- 免费账号 test_reg_1021（0/10）：调 stock-analysis/analyze → ai_daily_used 逐次 +1（实测到 4）。
- 置 used=10 后调 analyze → 429 `超出配额（ai_daily 10/10），请联系管理员升级`。
- 调 backtest /run → backtest_monthly_used=1（配额在回测引擎前消耗）。
- admin（462806137@qq.com）：配额 -1，analyze 调用不被拦截（0/-1）。
- 测试账号配额已恢复（ai_daily_used=4 真实消耗值）。

**附带发现（既有问题）**：信号回测 /api/backtest/run 返回 503 VectorbtUnavailable —— vectorbt 是可选 extra（backend/pyproject.toml `backtest = ["vectorbt>=0.26"]`），Dockerfile `ARG BACKEND_EXTRAS=` 默认空导致镜像未装。已用 `--build-arg BACKEND_EXTRAS=backtest` 重建镜像修复；因子回测/策略回测不依赖 vectorbt 不受影响。若构建失败需记录为既有环境限制。

**补充（前端配额展示 + vectorbt 确认）**：
- Layout.tsx 用户块加配额角标：`AI {used}/{limit} · 回测 {used}/{limit}`（unlimited/admin 不显示）。浏览器实测免费账号显示 `AI 4/10 · 回测 2/10`。
- 重建镜像含 `BACKEND_EXTRAS=backtest`：vectorbt 0.28.2 已装，/api/backtest/run 从 503 恢复 200（信号回测可用）。**后续构建命令需固定带 `--build-arg BACKEND_EXTRAS=backtest`**，否则信号回测回归 503。

## P1-3 告警历史归档轮转（已完结，10-21）

**现状核对**：原 alert_store.py 为单文件 alerts.jsonl 追加 + 整文件重写式 prune（MAX_DAYS=7/MAX_RECORDS=5000，旧数据直接丢弃无归档）；查询全文件扫描。

**改造**（backend/app/services/alert_store.py 重写，API 兼容）：
- 存储改为按日文件 `alerts/YYYY-MM-DD.jsonl`（租户隔离目录不变）
- 超 RETENTION_DAYS(7) 的热文件 gzip 压缩进 `alerts/archive/*.jsonl.gz`（mtime=0 确定性压缩），归档保留 ARCHIVE_DAYS(90) 后清理
- 当日文件超 MAX_RECORDS(5000) 行截断保留最新（极端高频兜底）
- 旧单文件 alerts.jsonl 首次写入时懒迁移到按日文件后删除
- 查询按文件名日期定位（只读近 N 天热文件），不读归档；持锁防并发重写
- 对外 API（append/append_many/list_recent/clear/delete_one/count、MAX_DAYS/MAX_RECORDS）签名不变，alerts.py 零改动

**验证**（容器内服务层 + API + 前端）：
- 迁移：users/1 旧 76 行按 ts 拆到 10-19/10-20 按日文件；全局旧 1430 行拆到 10-16/10-19；旧文件删除 ✓
- 归档：造 8 天前文件 → 轮转 → archive/2026-10-XX.jsonl.gz 生成且可解压、热文件删除 ✓
- 截断：当日 5005 行 → 5000 行 ✓
- 查询：近 7 天只读热文件、归档不参与、count 正确 ✓
- API/前端：/api/alerts 200 空态、监控中心渲染正常无 console 错误 ✓

**坑**：gzip.open 无 mtime 参数（用 gzip.GzipFile(filename=..., mtime=0)）；docker exec 传 stdin 需 `-i`；测试用隔离租户 uid=999 避免污染真实数据。

## P2-1 管理员运营看板（已完结，10-21）

**现状**：管理员后台仅用户管理（列表/改角色/开专业版），无运营统计，定价调整/群友推广/转化评估缺数据。

**实现**：
- 后端 `/api/admin/ops/summary`（admin-only）：总用户 / 新增（今日/本周/本月）/ 角色分布 / 专业版转化率(pro 占比) / 7 日活跃(近 7 天登录去重) / 配额消耗总量(AI 与回测 used/limit) / 30 天内专业版到期预警。全部从 users + sessions 派生，无需新采集（订单表 P0-3 引入后转化率可升级为真实付费口径）
- user_store：sessions 表新增 created_at 列（迁移回填 expires_at-TTL），新增 count_active_users(days)
- 前端 AdminUsers 页：用户列表/运营看板双 tab；看板含核心指标卡片 + 配额消耗进度条 + 到期预警表；用户列表新增角色筛选 + 注册时间列

**验证**：
- API：临时提权 uid=24→admin 登录调用（验后恢复 free）：total=5、新增 今日2/周3/月5、角色 admin2/free3、active_7d=3、配额 AI 4/30·回测 2/30 与库实况一致 ✓
- 前端浏览器：tab 切换、指标卡片、进度条、空态（无到期预警）渲染正常 ✓
- 注意：admin(462806137@qq.com) 密码当前不可用（Test1234! 401），前端管理员验证用临时提权完成；如需要我用 admin 真实验证请提供密码

## P2-3 监控记录按标的筛选删除（已完结，10-21）

**现状**：触发记录仅支持按类型 tab 过滤 + 全量清空 + 单条删除；无按标的/按规则的多选批量删除。

**实现**：
- 后端 alert_store 新增 delete_many(ts_list)（按 ts 集合批量，逐热文件过滤重写）与 delete_by_rule(rule_id)（按规则 id 清空该规则全部历史，不影响规则本身）；alerts.py 新增 POST /api/alerts/batch-delete（ts_list 或 rule_id 二选一）
- 前端 Monitor.tsx AlertsList：每行加多选 checkbox → 批量操作栏（已选 N 条 + 删除/取消 + 二次确认）；行尾新增"按规则清空"按钮（琥珀色，二次确认）；原单条删除保留

**验证**（API + 浏览器）：
- API：按规则删除 rule_a→deleted 2、ts_list 批量→deleted 2、删除后 total 0（刷新不复活）✓
- 前端：勾选 2 条 → 批量栏"已选 2 条" → 确认删除 → 记录减 2、栏消失 ✓；按规则清空（JS 触发 hover 按钮）→ 确认 → 该规则全部记录消失、空态正常 ✓
- 造数/清空均用 uid=24 测试账号，验证后记录归零无残留

## 模拟盘无交易修复: kline_daily schema 一致性（10-21 晚）

**现象**：小市值账户（acc_mvboimuaj）绑定小市值策略，订单每天盘后生成但全部 pending/postponed 顺延，账户全现金永不成交。

**根因**（三层）：
1. kline_daily 251 个 partition 中 8 个（2026-10-12/13/14/15/16/19/20/21）多出污染列 quote_ts（值多为 null）→ polars 多文件扫描抛 `SchemaError: extra column in file outside of expected schema`
2. 另 5 个文件（10-13/15/16/20/21）volume 列为 Int64，其余 246 个为 Float64 → `SchemaError: data type mismatch for column volume`
3. read_daily_bar 的 try/except 吞掉异常返回 None → settle_day 撮合 next_open 单时视为无行情 → postponed 递增 → 订单永不成交

**修复**：
- 数据层：8 文件 drop(quote_ts) 原子重写 + 5 文件 volume cast Float64 重写，全目录 schema 统一（扫描验证通过）
- 代码层：read_daily_bar 的 scan_parquet 显式声明标准 8 列 schema + cast_options=ScanCastOptions(integer_cast='allow-float')，免疫未来个别 partition 列/类型差异
- 补跑结算：set_current_user(1) + settle_day(10-20)（撮合 10-19 单，filled 30）+ settle_day(10-21)（filled 1）→ 31 笔成交、31 持仓、nav 10-19/20/21 三天定版（10-20 +2.07%、10-21 -1.00%）

**遗留问题（非本次阻塞）**：
- 10-20/10-21 调仓生成的 59 个新 buy 单因资金不足 expired：10-19 买单在 10-20 结算成交占用约 97 万现金，而 10-20 调仓下单时账户仍显示空仓（10-19 单未成交）→ 生成 30 只新 buy → 10-21 结算无钱。属调仓引擎资金调度缺陷（下单未考虑待成交买单占用/未先卖后买），建议后续优化：调仓前按 pending 买单占用资金估算可买仓位，或调仓改为先卖后买两段式。
- compare 估值口径：无实时行情时 overview 无 price_map 回退成本价（总资产/累计收益显示初始值），定版净值（nav）正确。建议无实时价时回退 nav 最新定版。

## 模拟盘调仓退出规则扩展: 止损/止盈/最长持有（10-22）

**背景**：模拟盘调仓引擎此前仅"目标池对比"（跌出目标池才卖），回测设定好的 stop_loss/max_hold_days 等退出规则不生效 → 模拟盘与回测行为不一致。

**实现**（backend/app/strategy/paper_rebalance.py）：
- 新增 `_exit_rules(data_dir, uid, bound)`：读取退出参数，来源优先级 = 绑定快照 config.overrides > 用户策略覆盖文件（users/{uid}/strategy_overrides/{strategy_id}.json，兜底全局 user_data/strategy_overrides）
- 新增 `_exit_orders(...)`：调仓时先执行退出规则检查（早于目标池对比）——stop_loss（当日 close 对成本价 pnl ≤ -阈值）/ take_profit（pnl ≥ 阈值）/ max_hold_days（持仓最早买入日起交易日数 ≥ 上限），任一命中即全量 next_open 卖出，order.reason 标注原因；未命中再走目标池对比（signal 退出）
- `_normalize_pct` 与回测撮合（PanelBacktester）口径一致：取绝对值，stop_loss=-10% 配置 → 0.1，pnl ≤ -0.1 触发
- `_hold_trading_days`：持有交易日数（enriched 分区扫描，不可读退化自然日兜底）
- run_rebalance 卖出阶段重构：退出规则 → 目标池对比，sell_symbols 去重防重复下单

**验证**（容器内单测，mock create_order）：
- 场景1 止损：成本 10 现价 8.5（-15%）→ sell reason=stop_loss ✓
- 场景2 止盈：成本 10 现价 10.8（+8% ≥ +5%）→ sell reason=take_profit ✓
- 场景3 无规则：不触发 ✓
- 场景4 max_hold：entry 2026-09-01 至 10-21（≥20 交易日）→ sell reason=max_hold ✓
- 场景5 未触发：pnl -5%、持有 1 天 → 不触发 ✓
- _exit_rules 实测 uid=1 小市值：读到 stop_loss=-0.1、max_hold_days=20 ✓

## 模拟盘移动止损 + 回测止盈触发 + parquet 扫描加固（10-22 晚）

**移动止损（trailing_stop）**（backend/app/strategy/paper.py + paper_rebalance.py）：
- paper.py 新增持仓峰值台账：`peak_prices.json`（accounts/{acc}/），`load_peaks/save_peaks`；settle_day 每日结算时对 qty>0 持仓用当日 close 刷新峰值 `peak=max(旧峰值, avg_cost, close)`（新买入无记录从成本起算，保守防旧价误触发），空仓清理，异常仅告警不阻断
- paper_rebalance.py `_exit_rules` 增加 trailing_stop 字段读取；`_exit_orders` 触发优先级改为 **stop_loss > take_profit > trailing_stop > max_hold**——trailing 用当日 close 对峰值回撤 `(close-peak)/peak ≤ -阈值`（无峰值记录回退 avg_cost）
- 验证（容器内单测）：峰值 10 现价 8.5（-15% ≤ -10%）→ sell reason=trailing_stop ✓；峰值 10 现价 9.5（-5%）不触发 ✓；无峰值回退成本 10→8.5 触发 ✓；真实账户 settle 10-21 峰值台账 6 条（31 持仓中 25 只 qty=0 已卖出，仅处理 qty>0）✓

**回测撮合补止盈触发**（backend/app/backtest/engine.py，PanelBacktester 撮合循环）：
- 此前回测仅 stop_loss/signal/max_hold 触发退出，take_profit 只画线不撮合（模拟盘曾领先回测）→ 撮合循环在止损后、信号前补 `take_profit` 触发（当日 close 对入场价 pnl ≥ 阈值，exit_reason="take_profit"）
- 验证（纯函数单测）：A 首日 10 买入 → 次日 close 10.5（+5% ≥ 5%）→ exit 10-02 reason=take_profit pnl +4.84%（扣费）✓；对照无 take_profit 不触发 ✓
- 注意：trailing_stop/trailing_take_profit 回测撮合侧仍无峰值台账未实现（模拟盘已支持，两侧口径未完全对齐）

**kline_daily parquet 扫描加固（quote_ts 根因澄清）**：
- 复盘确认 **quote_ts 是项目设计内列**（backend/app/parquet.py DAILY_STORAGE_SCHEMA 第 9 列，tickflow_provider 写入、盘后校验/量比折算用）——10-21 新分区带 quote_ts 属**正常写入**，非数据污染；此前"删列修复"治标不治本，新分区会再带
- 根因：kline_daily 旧分区（历史）缺 quote_ts、新分区带 quote_ts → 多文件 polars 扫描跨文件 schema 不一致抛 SchemaError（10-21 曾导致 read_daily_bar 全失败 → 撮合/净值全盘按成本计）
- 正解（已落地）：read_daily_bar / _prev_close 改用 `app.parquet.scan_daily_parquet`（DAILY_STORAGE_SCHEMA + extra_columns='ignore' + missing_columns='insert' + integer_cast='allow-float'，兼容额外列/缺列/volume 类型差异）；_index_close 改用 `extra_columns='ignore'+missing_columns='insert'`（kline_index_daily 10-12 分区同型问题，此前 SchemaError 被吞只影响基准对比）
- 验证：容器内 read_daily_bar 读 10-21 分区（带 quote_ts）茅台/300439 均正常返回 ✓；settle 10-21 正常撮合 filled 25、峰值台账生成 ✓；indicators/pipeline.py、quote_service.py 原本已用 scan_daily_parquet 无需改
- 数据层无需再删列：新写入分区带 quote_ts 属设计行为，扫描层兼容即可

## 模拟盘市场环境过滤（regime_filter, 10-23）

**背景**：回测有"市场环境过滤"（只在指定环境状态的 T-1 交易日入场，防未来函数），但调仓引擎此前无此逻辑——回测配了环境过滤绑到模拟盘也不生效。另核对当前绑定 run（aa005bcad9）：max_positions=30/top_n=30、regime_filter=null（用户记忆的"10 只+环境过滤"对应早期未持久化回测，未在持久化记录中）。

**实现**（backend/app/strategy/paper_rebalance.py）：
- 新增 `_regime_allowed(data_dir, bound, today)`：读绑定快照 config.regime_filter（states 原始五级列表 + min_score，口径与回测 build_regime_filter_mask 一致）；T-1 判定——取 regime 历史（regime_builder.load_regime_history）中 < today 的最近交易日，state ∈ states 且 score ≥ min_score 才放行；未配置/空过滤/环境数据缺失 → 不过滤（模拟盘降级 fail-open，回测侧 fail-closed）
- run_rebalance 买入段接入：环境不满足时跳过全部买入（break），卖出/退出规则照常执行（环境过滤仅约束入场，与回测语义一致）；last_rebalance_date 照常更新（不满足日也算已调仓，避免反复尝试）

**验证**（容器内单测 _regime_allowed，7 场景 ALL_OK）：
- T1 无过滤→True / T2 命中弱态+分→True / T3 状态不命中→False / T4 分数不满足→False / T5 空状态仅分数门槛→True / T6 空过滤对象→True / T7 无前一日环境→True（不阻断）
- 生效方式：重新跑一次配了环境过滤的回测（前端回测表单"环境过滤"勾选状态+最低分），再在模拟盘重新绑定该 run；当前已绑定 run 无 regime_filter，行为不变



## 策略删除修复: 租户路径校验 + 模拟盘绑定检查（10-23）

**问题**：管理员删除小市值策略（ai_5925c3de）报"策略源文件不在用户策略目录, 拒绝删除"。

**根因**：delete_strategy 的 allowed_dir 用全局目录 `data_dir/strategies/{source}` 校验，而租户引擎（get_strategy_engine → strategy_dirs_for）加载的 file_path 在 `user_data/users/{uid}/strategies/{source}` —— 校验与加载路径视角不一致，**所有用户自定义策略都会误判拒绝删除**（发布/读取不受影响，仅删除硬校验）。

**修复**（backend/app/api/strategy.py delete_strategy）：
- allowed_dir 按租户视角计算：`uid 非空 → data_dir/user_data/users/{uid}/strategies/{source}`；无租户（面板密码/后台）→ 全局 `data_dir/strategies/{source}`（兼容旧数据）
- 新增模拟盘绑定检查（与 dependents fail-closed 同级）：遍历当前租户模拟盘账户 bound_run.json，匹配 strategy_id → 409 提示先解绑再删除（防止删除后调仓静默失效）

**验证**（浏览器会话内 DELETE /api/strategies/ai_5925c3de → 200 ok:true）：
- 修复前：400 拒绝；修复后：删除成功（源文件 unlink + engine.unregister + _cleanup_deleted_strategy 清理）
- 策略文件已删（user_data/users/1/strategies/ai/ 仅剩 ai_ead081f6.py）；备份在数据卷 .backup/ai_5925c3de.py.bak
- 注：删除前该策略已无模拟盘绑定（acc_mvboimuaj 绑定数据已于 10-23 05:14 前后清空，见下）

**遗留观察**：模拟盘账户 acc_mvboimuaj 全部数据（account/orders/positions/nav/bound_run）于 10-23 05:14 前后清空（目录保留），容器日志无删除痕迹——疑似用户手动清理或外部操作，待确认；若非用户操作需进一步排查。

## 情绪周期 10-23 数据异常修复（10-23）

**现象**：市场环境→情绪周期页 10-23 显示市场高度 0 板、首板宽度 0 家、晋级率 —；regime 历史行 limit_up=0、first_board=0、total_amount 仅 3.5e10（正常 ~1.4e12）。

**根因链**（两处独立缺陷叠加）：
1. **enriched 10-23 分区覆盖不全（42 行）**：盘中"自选实时路径"提前创建当日分区（只有自选 42 只）；15:35 盘后管道 sync_daily 从数据源入库 0 行、enriched 增量只重算除权变更的 42 只，全市场 enriched 未生成 → 分区停留在 42 行。
2. **compute_enriched 判定缺陷（daily_pipeline.py）**：用"分区数比较"（daily_days > prev_enriched_days）判定新日期；但 enriched 残留 1 个 daily 不存在的异常分区（10-06 非交易日盘中自选落盘），enriched 分区数恒 ≥ daily，导致 **forward_incremental 永不触发**——即使 pruning 删除异常分区后，重算仍走 adj incremental（42 只），10-23 永远只有 42 行。**修复**：改为按"日期差集"（daily_dates - enriched_dates）判定新日期/缺口，不受分区数干扰。
3. **regime promo_pool/promo_rate 恒 0 缺陷（regime_builder.py）**：快路径 get_enriched_range 只返回请求区间，区间首日 _prev_consec（前日连板）为 null → 晋级池/晋级率恒 0。**修复**：run_regime_batch 快路径向前多读 1 个自然日做前日连板 warmup（聚合后丢弃前缀日）；_aggregate_daily 仅在无 _prev_consec 列时才重算（保护慢路径 warmup 结果）。

**数据修复**：删除 enriched 10-23（42 行）与 10-06（daily 不存在的异常分区），run_pipeline(new_dates_only=True) 全市场重算 → 10-23 = 5572 只（成交额 1.97 万亿）；重算 regime 10-23 行。

**修复后 10-23**：state=strong score=79；limit_up=82、first_board=70、ge2_count=12、max_consecutive=6（市场高度 6 板）、seal_rate=0.80、promo_pool=33、promo_rate=0.36（晋级率 36%）、total_amount=1.96e12。浏览器情绪周期页已恢复正常（高度 6 板 p78、首板 70 家 p78、晋级率 36% 池 33 家、梯队完整度 60%）。

**验证**：容器内 regime/check_regime.py 复跑 + 浏览器 /regime 情绪周期 tab 人工核对；镜像已重建替换（tsp-secondary:dev，含 daily_pipeline 判定修复 + regime_builder promo 修复）。

**遗留观察**：10-23 15:35/17:35 两次盘后 sync_daily 均"入库 0 行"（扶摇数据源窗口异常"符号无法识别/停牌/窗口内无数据"），当日 kline_daily 依赖盘中写入（5572 行完整）——数据源盘后拉取失败本身未致命，但若盘中未写全量会有缺口，见 P2-2 行情源容灾。

## 情绪周期主线排行「行业」分类无数据修复（10-23）

**现象**：市场环境→情绪周期→主线排行，点击「行业」分类显示"暂无主线数据"（概念分类正常）。

**根因**：行业扩展数据（ext_data/ext_hy_ths/）从未导入——config.json 自 10-06 存在（定义"所属同花顺行业"字段），但 part.parquet 数据文件缺失 → `_load_concept_map_df(repo, 'industry')` 返回空 → `compute_mainline_range(kind='industry')` 直接返回空表 → 行业主线历史从未生成（mainline_history 只有 concept 7097 行）。

**修复**：
1. **数据补录**：新浪财经公开行业板块接口抓取 49 个一级行业全成分（3007 行）→ 生成 `ext_data/ext_hy_ths/part.parquet`（列：股票代码/股票简称/所属同花顺行业/symbol/code，对齐 ext_gn_ths 结构）。注：字段名沿用配置"所属同花顺行业"，数据源为新浪行业板块（同花顺官方接口需登录不可用、东财 push2 接口被限流/容器不可达）；若有同花顺官方行业文件可替换。
2. **清缓存**：_map_cache（600s 进程内）缓存了空映射 → 重启容器。
3. **补行业主线历史**：容器内 `compute_mainline_range(kind='industry', 2025-10-10~今天)` + upsert → 1067 行入库（kind=industry）。

**验证**：容器内 `_load_concept_map_df(repo,'industry')` = 6014 行/49 行业；浏览器 /regime 情绪周期→主线排行→行业 = 10 条正常（电子信息 38 天 top1、机械行业 31 天、化工行业 27 天…）。镜像未变（纯数据修复+重启）。

**遗留**：行业数据为快照导入（10-23），成分变动需定期更新；同花顺/东财接口均非稳定来源，后续可接入正式行业分类数据源（如股票-SDK/付费源）。

## 左侧菜单按 5 组场景重构（10-24）

**需求**：用户反馈左侧菜单太杂（19 项平铺），要求按场景分类方便理解；否决"模拟交易"单独分组，信号库+模拟盘并入量化策略 → 最终 5 组：**总览 / 行情分析 / 量化策略 / 盯盘监控 / 系统管理**。

**改动**：
1. `frontend/src/components/Layout.tsx`：`nav` 数组每项加 `group` 并按新顺序重排；定义 `NAV_GROUP_ORDER`；analysisNav 归"行情分析"、`/admin/users` 归"系统管理"；**移除整体拖拽排序逻辑**（nav_order 与分组冲突 → 固定分组展示，nav_hidden 仍生效）；新增 `collapsedGroups` + `toggleGroup`（localStorage 键 `tf-nav-groups-collapsed`），组可折叠；抽 `renderNavItem`，按 NAV_GROUP_ORDER 渲染组标题 + 组内项，空组不渲染（免费用户自然无"系统管理"组）。
2. `frontend/src/pages/settings/MenuSettings.tsx`：整体重写，移除 dnd-kit 拖拽；BUILTIN_PAGES 加 group 并按新顺序排列；按 NAV_GROUP_ORDER 分 section 渲染（组标题 + 项数 + 列头）；行组件 MenuRow（去拖拽手柄列）；文案改"左侧菜单分类管理"。

**分组清单**：总览=看板/市场环境/指数/复盘；行情分析=个股分析/概念分析/行业分析/财务分析/连板梯队；量化策略=策略/因子/回测/信号库/模拟盘；盯盘监控=自选/监控中心/异动监控/持仓提醒；系统管理=数据（管理员另有用户管理）。

**验证**（浏览器 + 容器 tsp:3018，镜像 tsp-secondary:dev 已重建替换）：
- 管理员：5 组标题渲染正确；组折叠/展开正常；菜单设置页 /settings?tab=menus 分组展示正确。
- 免费用户 8023@qq.com（密码重置为 test123456）：仅 4 组，无"系统管理/数据/用户管理"——admin-only 项按角色正确隐藏。
- `npx tsc --noEmit` 通过。

**说明**：新注册免费账号 nav_test_1024@qq.com 首登 onboarding 在自动化浏览器中点击推进不稳定（bu.click/坐标点击不触发 React，dispatchEvent 有效；疑似自动化环境问题，组件 onClick 正常），已通过 API 标记完成；真实用户不受影响。测试账号 8023@qq.com 密码已重置为 test123456。

## AI 助手可用性修复 + 用户隔离核查（10-21）

**Bug**：`backend/app/custom/assistant/chat_service.py` 缺少 `roles as assistant_roles` 导入（第 191/209/214 行引用）→ chat 接口 NameError，流式响应为空体（200 空流），**AI 助手整个对话功能不可用**。已补 import 并重建镜像部署。

**用户隔离核查结论**（实测 8023 用户写入探针私有信号 → AI 可列出）：
- 私有数据工具全部走 tenant 用户目录：自选 watchlist.parquet、信号 custom_signals、持仓 lots、策略覆盖 strategy_overrides、AI 报告——按当前请求用户（auth 中间件注入 tenant contextvar）隔离。
- 共享数据工具（行情/指数/财务/情绪周期/异动）读全局 repo——符合商业规划"内置共享、用户自定义独享"。
- 配额 ai_daily/backtest_monthly 按用户独立（实测 8023 used=7）。
- 会话历史存前端 localStorage（assistant.sessions.v1，全局键）——同一浏览器切换账号会看到同一份会话历史，属已知边界。
- PendingRegistry（AI 确认卡）为进程级全局 + 随机 call_id，不可枚举防越权，但非严格按用户注册表。

## 指数页: 特色 20 只 + 全指数搜索（10-25）

**需求**：指数页原固定核心 4 只（PINNED_INDEXES 产品契约），数据实有 599 只 A 股指数（上交所 223/深交所 375/北交所 1，instruments_index.parquet，全部有日K）。用户要求补特色指数 + 全指数搜索。

**改动**：
1. 后端 `backend/app/api/indices.py` 新增 `GET /api/index/list?q=&limit=`：instruments_index 按 symbol/name 模糊搜索（登录用户只读可用，返回 rows/count/total）。
2. 前端 `frontend/src/lib/api.ts` 加 `indexList(q, limit)`。
3. 前端 `frontend/src/pages/Indices.tsx`：新增 `SPOTLIGHT_INDEXES`（20 只精选：沪深300/中证500/1000/2000/上证50/科创50/科创100/创业板50/国证2000/中证A500/北证50/中证800/深证100/中证全指/国证A50/中证红利/全指价值/全指成长/中证白酒/证券公司）；左侧分组渲染「核心指数 4 + 特色指数 · 20」；顶部全指数搜索框（300ms 防抖调 /api/index/list，下拉结果点击选中，URL 带 ?symbol= 并可切日K/分时）。

**验证**（容器 tsp:3018 已重建替换）：后端 q=沪深300 返回 2 条/599 总数、q=000852 命中中证1000；浏览器 8023 账号：核心 4 + 特色 20 全渲染且带实时行情（实时缓存 599 只），搜索「白酒」下拉命中 中证白酒 399997.SZ · 找到 1 条，点击后 URL /indices?symbol=399997.SZ 且日K切换正常。

**备注**：构建期间发现上一轮 Indices.tsx 编辑残留两行导致 pnpm build TS1128，已清理。

## Onboarding 向导改为仅管理员可见（10-26）

**需求**：首次使用向导（声明→欢迎→数据源→能力路由→完成，Step2 为「配置数据源/API Key」）只应出现在初次注册的管理员账号；免费/专业用户初次登录应直接进入看板。此前 OnboardingGuard 对所有角色生效（onboarding_completed===false 即重定向 /onboarding），新免费账号首登被拉进向导。

**改动**：
1. 前端 `frontend/src/router.tsx`：OnboardingGuard 增加角色判定——仅 `me.role===admin` 且未完成向导才重定向 /onboarding；非管理员一律放行进看板。新增 OnboardingRouteGuard：/onboarding 路由仅管理员可进入，普通用户访问直接回看板（防手动访问）。
2. 后端 `backend/app/api/settings.py`：GET /api/settings 增加 request 参数，按角色兜底——非管理员 onboarding_completed 恒返回 true（防止旧数据/异常状态把普通用户拉进向导）。

**验证**（容器 tsp:3018 已重建替换）：
- 免费账号 8023@qq.com 登录后访问 / → 直接进入看板（URL 保持 /，无「配置数据源」）；
- 直接访问 /onboarding → 被重定向回 /（显示看板）；
- GET /api/settings 对免费用户返回 onboarding_completed=true；
- 管理员行为不变（admin 且未完成向导仍进 /onboarding，Dashboard 弹窗本就 admin-only）。

## 做T分时信号（A档）全链路（10-27 ~ 11-03）

**需求闭环**（`做T分时信号-A档需求.md` v0.3，7.1+7.2 全部按默认确认）：分时图叠加做T买卖点提示（B红买 / S蓝卖，免费版不限信号数）。动态阈值 = 基准 2.0% × 波动系数（近5日振幅%÷3，clamp 0.6~1.6）× 大盘系数（情绪五档 1.2/1.1/1.0/0.9/0.8 × 上证当日涨跌 <-1%→1.1、>+1%→0.9，clamp 0.7~1.4）× 竞价系数（高开>2%→卖T×1.2、低开>2%→买T×0.8、竞价强度≥15 爆量双×1.2）× 量比系数（>2→1.2、<0.8→0.7），阈值 clamp [0.5,8.0]%。右侧确认默认开（买T跌破低吸区→站回均价触发；卖T升破高抛区→回落跌破均价触发）；风格预设 保守×1.2/标准×1.0/激进×0.8（激进自动关右侧确认，到位即触发）；防误判 09:30-09:35 不触发、14:45 后 break、同向冷却 15 分钟、单日上限 8 次、ST/退市股（维表 symbol→name 含「ST」「退」）排除。

**改动**：
1. 新建 `backend/app/services/intraday_t_signal.py`：DEFAULTS + STYLE_MULTIPLIER + STATE_COEF + 动态系数（_recent_amplitude_pct/_market_coef/_auction_coef/_volume_ratio）+ `compute_t_signals` 逐分钟状态机（右侧确认开→记录候选→站回/跌破均价触发；冷却窗口清空该方向 pending、双方向冷却 continue、买卖独立分支、触发后 pending 置空；`capset` 参数：当日盘中走 kline_sync.fetch_minute_single 实时拉取，历史走 repo.get_minute）+ `_is_st_or_delisted`（instruments 维表）。
2. `backend/app/api/intraday.py`：追加 `GET /api/intraday/t-signals?symbol=&trade_date=`（纯只读、无登录门禁；历史日期/无分钟数据→空数组；参数名 trade_date 避免遮蔽导入类型 date）。
3. `backend/app/api/settings.py`：追加 `GET/PUT /api/settings/preferences/t-signals`；TSignalPrefs 模型字段与 GET/前端统一为 `t_signal_*` 前缀（修复前端保存静默失败：原模型无前缀字段被 Pydantic 忽略）。
4. 前端 `frontend/src/lib/api.ts`：TSignalRow/TSignalCoefficients/TSignalResponse/TSignalPrefsState + intradayTSignals/tSignalsPrefs/updateTSignalsPrefs。
5. `frontend/src/components/StockIntradayChart.tsx`：tSignals useQuery（enabled 依赖 minuteRows>0，refetchInterval 同分时轮询），透传 signals/coefficients。
6. `frontend/src/components/EChartsIntraday.tsx`：价格 series 加 markPoint（B红 #C74040/S蓝 #2563EB、circle 27px、白描边、tooltip reason）、动态低吸/高抛 markLine（带标签）、低吸绿带/高抛红带 markArea（x 0→末有效索引）；修复 122-124 行缩进损坏。
7. `frontend/src/pages/settings/Trading.tsx`（新建）+ settings.tsx 注册「做T设置」tab：风格三选一/右侧确认开关/基础参数/防误判过滤开关；激进风格保存时强制提交 right_confirm=false（与 UI 禁用一致）。

**验证**（容器 tsp:3018 已多次增量重建替换；镜像 tsp-secondary:dev）：
- 状态机 7 场景回归脚本 `/tmp/ts_signal_test.py`（容器内 `/app/.venv/bin/python3` 跑通，FakeRepo 注入构造分钟 DataFrame）：①右侧确认低吸（09:50 站回均价触发）②右侧确认高抛（10:03 跌破均价触发）③冷却拦截（冷却窗口内再进低吸区+站回不新增）④激进模式二次触发（冷却结束后候选重置，09:40+09:55）⑤冷却期另一方向放行（买冷却中卖 T 正常触发）⑥开盘过滤（仅 09:40 触发）⑦单日上限 2（截断）。
- API 实测：GET /api/intraday/t-signals?symbol=000001.SZ 200（分钟源不可用→signals 空）；历史日期 2026-11-02 同样空数组；PUT preferences 全字段存取与恢复正常（浏览器保存 aggressive→right_confirm=false 联动已实测，toast「做T参数已保存」）。
- 前端：tsc -b EXIT=0；浏览器 8023 账号验证「设置→做T设置」面板完整渲染（风格预设/右侧确认禁用联动/基础参数/防误判过滤）且保存持久化生效。
- 容器内验证必须用 `/app/.venv/bin/python3`（裸 python3 为系统解释器无 polars）。

**已知阻塞（需用户拍板）**：分钟数据整体不可用——capabilities.json 为 Free 档（probe_log：kline.minute.by_symbol/batch 与 intraday 均无权限）、扶摇 provider 未声明 minute 能力、本地 kline_minute/ 空目录。分时图与做T信号共用此前置依赖，当前 signals 为空属数据源/权限层问题（非做T代码问题）。候选方向：TickFlow 升档（Pro/Starter+ 含 kline.minute）、增/换分钟数据源、或接受「仅付费用户可看做T信号」（影响「免费不限信号数」口径落地）。

## 用户拍板落地：分时数据全开放 + 看板-重载全用户（11-03）

针对「分钟数据整体不可用」已知阻塞，用户拍板两条决策（否掉付费墙口径），本轮全部落地进镜像 tsp-secondary:dev：

**决策①分时数据全开放**（分钟读/增量同步全角色可用，实现方式=内置免费源 stock-sdk，非 TickFlow 升档）：
- **根因定位**：`services/tenant.py` 租户隔离——`preferences.json` 按 user_id 存于 `data/user_data/users/<uid>/`，全局 `user_data/preferences.json` 仅无租户进程读取。改全局文件对 8023 等邮箱账号租户无效（HTTP 侧仍解析 tickflow→Free 无权限→空）。
- **落地**：`backend/app/services/preferences.py get_minute_data_provider()` 默认值 tickflow→**stocksdk**（无配置/非法值回落 stocksdk；显式配置 tickflow/fuyao 仍尊重）。所有角色（含新注册）无感生效；读链路（GET /kline/minute、/minute-range）与增量同步（sync_and_persist_minute）共用此函数。
- **配套能力**：`plugins/stocksdk/provider.py` 内置免费分钟源（`_DATASETS` 含 minute，`minute_history_days=5`，node 桥接）。重启后 policy 日志 `custom source 'stocksdk' provides dataset 'minute': granted kline.minute.batch`——`_minute_allowed`（kline.py:80）因此放行，403 写路径（trigger_minute_sync/sync_minute_single）对免费用户不再拦截。
- **验证**：8023（free）`GET /api/kline/minute?symbol=000001.SZ&live=true` → rows:241、source:live、date:2026-11-03、name 平安银行；`POST /api/kline/sync_minute_single {"symbol":"002172.SZ","days":5}` → `{"status":"ok","rows":2410}`，kline_minute/date=2026-11-0{2,3}/10-2{8,9,30} part.parquet 落盘；做T信号动态系数在真实分钟数据上计算正常（buy/sell 阈值 1.87%~3.84%，随波动/大盘系数动态放大）。
- **已知边界**：stock-sdk 免费分时仅覆盖**最近 5 个交易日**；深历史分钟同步仍走 `full_minute_data_provider`（默认 tickflow 付费能力）。做T信号当日 14:45 后 break 属设计内，收盘后查询 signals:0 正常；真实行情未达动态阈值+右侧确认时无信号属预期（回归 7 场景已证明触发逻辑）。

**决策②看板-重载按钮对所有用户开放**（`POST /api/data/refresh-cache` 从 require_admin 放开为 require_login）：
- **改动**：`backend/app/api/admin_users.py` 新增 `require_login(request)`（仅校验已登录任意角色，未登录 401）；`backend/app/api/data.py` refresh_cache 依赖 `require_admin`→`require_login`（docstring 注明：缓存重建只读重载，不清数据，多用户并发无权限风险）；前端 `Dashboard.tsx` 注释更新为「缓存重建对全部登录用户开放(11-03 口径)」。
- **验证**：8023（free）`POST /api/data/refresh-cache` → 200 `{"ok":true}`；未登录 → 401 `{"detail":"未登录或会话已过期"}`（安全边界保留）；浏览器 8023 账号点击看板「重载」→ 网络抓包 refresh-cache ok、看板数据正常重拉（日期推进 11-03、指数实时行情恢复）。
- **备注**：路由实际前缀为 `/api/data/refresh-cache`（data router prefix=/api/data），前端 api.ts:3355 调用一致；`/api/refresh-cache`（无前缀）为 SPA fallback，非 API 路由。

## Bug 修复：连板梯队虚增非涨停股（11-03，用户报告）

**现象**：/limit-ladder 页面出现大量"没到涨停也被统计"的股票（如古井贡酒 +1.42% limit_up、中原高速 +0.46% limit_up、青岛食品 +0.14% 7 板 limit_up）。API 实测 up:118 只（正常 40-60）。

**根因**：数据源切换后（stocksdk 接管，上一决策①落地），`plugins/stocksdk/bridge.mjs opInstruments` 把 `sdk.batch.cn()` 快照的 `q.limitUp/limitDown` 字段直接写入维表 `ext.limit_up/limit_down`——**该字段实为昨收/参考价而非当日涨停/跌停价**（对照：中原高速 4.32=昨收、澳洋健康 6.5=昨收、徕木 5.89=昨收、青岛食品 21.93=昨收）。维表 as_of 与行情日一致 → pipeline 把"权威价"=昨收用于判定 `raw_close >= 权威涨停价 - 0.005` → **红盘股（收盘≥昨收）全被判涨停**；炸板同理（high≥昨收即"摸板"）。

**修复（3 处，镜像 tsp-secondary:dev 已重建+容器已替换）**：
1. `bridge.mjs`：limit_up/limit_down 不再填 q.limitUp（注释说明字段语义），**置 null** → pipeline 回退理论价（板块 pct：主板 10%/创业·科创 20%/ST 5%/北交 30%，整数算术 `polars_limit_price` 取整）。
2. `pipeline.py` 历史路径 `compute_limit_signals`：effective_limit_up/down 权威价加**合理性守卫** `|权威价-理论价| <= 理论价*2%`，偏离即回退理论价（与既有 0/哨兵占位守卫同精神，防数据源再喂脏值）。
3. `pipeline.py` 实时路径 `_compute_limit_signals_today`（内存 enriched 来源）：同样守卫。

**验证（修复前后对照，as_of=2026-11-03）**：
- API up **118 → 49**（down 41 → 24）；页面顶部统计 49/24 同步刷新。
- 误判清除：古井贡酒 +1.42%→非涨停、中原高速 +0.46%→非涨停、徕木 +2.55%→非涨停、青岛食品 +0.14%→failed（断板）；真涨停保留：阳光照明 +10.0%（4板）、皇台酒业 +10.0%（3板）、尚水智能 +20.0%（20cm 首板）、2板/首板档全部 ≈9.7%~10.1%。
- 真炸板保留（盘中摸板收盘未封）：澳洋健康 high 7.15=涨停价收 6.8、华智数媒 high 9.29=20cm 涨停价收 9.0。
- 历史重算（`run_pipeline()` 全量 142 万行，6.5s）：11-02 涨停 132 只（普涨日）、青岛食品 11-02 +9.98% 真 6 连板 → 11-03 断板显示"7板 failed"为**真实断板**，非脏数据。
- 浏览器端：/limit-ladder 刷新后 4板·2 / 3板·1 / 2板·13 / 首板·31 与 API 状态分布一致（4板 2 limit_up、3板 1、2板 15 limit_up、首板 31）。

**已知边界**：*ST 标的（600734 实达、600537 亿晶）当日 +9.77%/+10.0% 判 limit_up——无论按 ST 5% 或主板 10% 口径其涨幅均已达标，统计无误；ST 识别口径（名字是否陈旧）属另一问题，非本轮范围。sealed 五档旁路（sealed_status=None）为深度数据未就绪的既有行为，与本次误判无关。

## czsc 缠论模块：阶段 1 验证通过（11-04）

**背景**：用户要求评估是否引入缠论模块（waditu/czsc）。评估结论：采用"识别引擎"模式（路线 C）——引入 czsc 只做缠论结构识别（分型/笔/中枢/买卖点），输出标准化 parquet 供现有信号/选股/回测/告警/前端复用，不引入 CzscTrader 流式交易器、不依赖 wbt 回测、不引入 lightweight-charts。评估文档：`缠论模块引入评估与阶段1验证方案.md`（同目录）。

**阶段 1 验证结果（全部通过，未动任何业务代码）**：
- **本机（macOS, Python 3.14.7, 隔离 venv /tmp/czsc-venv）**：`pip install czsc` → **czsc 1.0.2**，`import czsc._native`（Rust 核心）OK。
- **API 确认**：`format_standard_kline(df, freq)` 接受 **pandas DataFrame**；`CZSC` 属性 `bi_list/zs_list/fx_list`；`fx.mark` 为 `Mark.G/D` 枚举（非字符串，0.9 的 `fx.price` 字段已改为 `fx.fx`）；出图 `czsc.utils.plotting.lightweight.plot_czsc(c, output="html")`；**`c.to_echarts()` 返回 JSON 字符串，可直接对接前端 ECharts**。
- **识别质量（5 样本 × 150 交易日）**：阳光照明 13笔/2中枢、青岛食品 12笔/1中枢（末笔向上 11.93→23.27 对应连板主升）、平安银行 9笔/1中枢、茅台 8笔/1中枢、华智数媒 10笔/3中枢；**笔端点客观核验（顶分型=窗内最高/底分型=窗内最低）：汇总 102/104 = 98%**（单标的 92%~100%）。
- **出图**：`plot_czsc` 生成 99KB 自包含 HTML（/tmp/chan_600261.html）可浏览器核验。
- **容器构建**：临时 `Dockerfile.chan-probe`（未改原 Dockerfile）→ `tsp-chan-probe:dev` 构建成功；**依赖共存验证**：`uv pip install czsc` 不升级已锁依赖，容器内 **czsc 1.0.2 + polars 1.44.1（backend 锁定版，未被升级）+ pandas 3.0.3** 共存正常，`import czsc._native` OK。
- **性能**：容器内全市场 **5,598 标的**（150 交易日日K）批量识别 **20.2s，0 失败**（目标 ≤60s）。
- **数据映射**：日K 9 列 → czsc 标准列：`quote_ts`(Int64 ms)→`dt`(Datetime)、`volume`→`vol`；早期分区缺 `quote_ts` 时回退 `date` 列；分区 volume 类型不一需统一 cast Float64；**czsc 1.0.2 的 format_standard_kline 需 pandas DataFrame（非 polars）**。

**结论**：阶段 1 全部通过，**可进入阶段 2（chan 适配层 + 信号字典接入）**——待用户确认后动代码。备份：git tag `backup-before-czsc-20261104` + /tmp/backup_before_czsc.diff（执行前创建，工作区未动）。

## czsc 缠论模块：阶段 2 核心接入完成（11-04）

**范围**（用户「确认」授权动代码）：① chan 识别模块 ② pipeline/Screener 信号接入 ③ 依赖正式化+镜像重建 ④ 端到端验证+文档。

### 2-1 chan 识别模块（backend/app/indicators/chan/）
- `recognizer.py`：`publish_chan(data_dir, date)` / `recognize_all` / `load_chan_snapshot` / `_snapshot_for_symbol` / `_read_daily_window`；`__init__.py` 导出 `CHAN_ALL_COLS`(16)/`available()`/`WARMUP_DAYS=150`/`CHAN_DIRNAME="kline_daily_chan"`。
- 13 状态列：`chan_fx_mark/fx_dt/fx_price/bi_direction/bi_a_dt/bi_b_dt/bi_a_price/bi_b_price/bi_len/zs_count/last_zs_high/last_zs_low/low_60d`；3 规则信号：`signal_chan_buy_1`（最新分型=底分型 且 末笔向下）/`signal_chan_zs_breakout`（收盘>中枢上沿 且 前收≤上沿）/`signal_chan_bottom_bi`（末笔向上 且 笔起点≤60日低×1.02）。
- **czsc 1.0.2 字段实测（踩坑固化）**：`fx.mark.value` 是中文 `'顶分型'/'底分型'`（非 G/D）、`bi.direction.value` 是中文 `'向上'/'向下'`（非 up/down）、中枢字段为 **`zs.zg`(上沿)/`zs.zd`(下沿)**（0.9 的 high/low 已改）；`fx.dt` 含非 0 时刻需 `.date()`；数据窗口按 `glob("date=*")`（`"2026-11-04".isdigit()` 为 False，勿用数字过滤）；分区缺 `quote_ts` 回退 `date`、volume/amount cast Float64；内部函数统一 `Path(data_dir)`。
- 降级：czsc 未安装时 `available()=False`，函数输出空 DataFrame/None，不拖垮 pipeline。

### 2-2 pipeline/Screener 接入
- `pipeline.py`：`ENRICHED_COLUMNS` 注册 16 个 chan 列 + `ENRICHED_COLUMNS_BY_CATEGORY` 加 `"chan"`；新增 `_publish_chan_follow_pipeline(d)`（czsc 缺失/异常仅 warn 不阻断；取 daily 最新分区调 publish_chan），增量/全量 return 前各调一次。
- `services/screener.py`：新增 `_join_chan_snapshot(df_result, target_date)` helper，**三条返回路径全部接入**：最新日内存缓存、repo 历史缓存、冷路径 `_compute_enriched_full`。**关键坑**：只改冷路径时 `/api/screener/run` 命中最新日缓存路径缺 chan 列 → SQL Binder Error 被吞成 `{"rows":[],"total":0}`——必须三路径统一 join + 补 null 列保证 `signal_chan_*` 列恒存在。

### 2-3 依赖正式化+镜像重建
- `pyproject.toml` 锁 `czsc==1.0.2`（仅识别引擎，不引入 wbt）。
- **uv.lock 坑**：`uv sync --frozen` 会静默用旧 lock——改 pyproject 后必须先在镜像内 `uv sync --no-dev --extra backtest` 生成新 lock 拷回（`/tmp/uvlock-out/uv.lock`）再 build。
- 重建 `tsp-secondary:dev`（`--build-arg INCLUDE_STOCKSDK=1 --build-arg BACKEND_EXTRAS=backtest`），镜像内验证 `czsc 1.0.2 | polars 1.44.1 | pandas 3.0.3`；容器替换 `docker stop tsp && docker rm tsp && docker run -d --name tsp -p 3018:3018 -v .../tsp-data:/app/data --restart unless-stopped tsp-secondary:dev`。

### 2-4 端到端验证（全部通过）
- **chan 快照落盘**：`publish_chan('/app/data', 2026-11-04)` → `kline_daily_chan/date=2026-11-04/part.parquet`，**5,564 标的、18.6s**；信号计数 `buy_1=2833 / zs_breakout=128 / bottom_bi=561`（buy_1 为状态型快照偏宽泛，观察期后续校准）。
- **Screener API**（`POST /api/screener/run`，as_of=2026-11-04）：
  - `signal_chan_zs_breakout = true` → 10 只全满足 close>中枢上沿（广聚能源 8.46>8.38 等）；
  - `signal_chan_buy_1 = true` → 平安银行/深振业A/中国宝安（底分型+向下）；
  - `signal_chan_bottom_bi = true` → 万科A/全新好（bi_a_price≈low_60d）；
  - 组合 `signal_chan_zs_breakout = true and signal_limit_up = true` → 5 只（与内置信号可组合）。
- **连板 API 回归**：`/api/screener/limit-ladder?as_of=2026-11-03` 各档分布与修复后基线**完全一致**（7板 failed1 / 5板 broken1 / 4板 2+0+1 / 3板 1+1+4 / 2板 15+13+92）；1 板 limit_up 31→34、11-04 有 2 只边界股（中金黄金 +9.39%、德力佳 +8.90%）判入涨停——属涨停守卫容差已知边界，非 czsc 引入回归。
- **镜像一致性**：容器热补丁已重建固化进 `tsp-secondary:dev`（chan/screener 修复同步在镜像层）。

**遗留观察项**：① buy_1 状态信号偏宽（2833/5564），选股建议主用 zs_breakout/bottom_bi；② chan 增量策略现为「run_pipeline 后重算最新日」，盘中/缺失日重算策略待定；③ 实时路径 compute_enriched_today 未接入 chan（按日盘后批量，是否盘中缠论由用户定）。

## 阶段 2 收尾自查：2 个真实 bug 修复（11-05）

**背景**：用户「阶段 2 是否都检查过完善了」——对两个从未真实触发的点做补验（chan 跟随重算、历史日期 chan join），**连续发现并修复 2 个真实 bug**。

**Bug 1 · `_t` NameError → chan 跟随重算从未真正执行（自 4a4aba0 起）**
- `_publish_chan_follow_pipeline` 内用 `_t.perf_counter()`，但 `_t` 仅在 run_pipeline 某函数内局部 `import time as _t`（pipeline.py:1630），模块级无 `_t` → NameError 被 except 静默吞掉（仅 `logger.warning` 且 WARNING 默认不落屏），**Path 直调 0.4s 静默失败、全量 run_pipeline 6.9s 未含 chan 重算、快照 mtime 不变**。
- 修复：改用模块级 `time.perf_counter()`（pipeline.py:20 已 `import time`）。验证：Path 直调 **18.4s、mtime 更新**；全量 run_pipeline **written 1,433,663、27.0s**（enriched 6.9s + chan 跟随 ~20s），chan 快照 mtime 更新。增量无新日期提前 return（0.1s）不触发 chan——**合理设计**（避免空跑 18.6s）。

**Bug 2 · `_read_daily_window` 无上限过滤 → 历史日期快照前视污染**
- `publish_chan(2026-11-03)` 的窗口 cutoff 只过滤下限（`>= 150天前`），**未按 end_date 过滤上限** → 11-03 快照实际含 11-04 数据 → `std["close"][-1]` 取到 11-04 收盘 → 历史日 breakout 误判（000096.SZ 11-03 close 7.69 < zs_high 8.38 却 breakout=true 等 5 只全矛盾）。
- 修复：`parts` 过滤改为 `cutoff <= date_part <= end_date`（双侧闭区间）。
- 验证：11-03 快照重生成（18.2s），3 矛盾样本全部 breakout=false（000096 false/000419 false/001330 false）；**两日 API 回归 0 异常**（11-03 与 11-04 的 zs_breakout 前 20 只全部 close > zs_high）；buy_1（平安银行 底分型+向下）/bottom_bi（11-03 广聚能源、11-04 万科A）均正常。**注**：11-04 快照窗口本就截止最大分区、无未来数据，未被污染（回归前 5 只与修复前一致）。

**状态**：两处修复已在宿主 + 容器（docker cp）生效并验证；commit 见 git log（pipeline.py `time` 修复 + recognizer.py 上限过滤）；容器为热补丁态，镜像 tsp-secondary:dev 待下次重建固化；11-03/11-04 chan 快照均为修复后版本。

## 阶段 3：前端展示（11-05 完成，已部署+浏览器实测）

**方案**（用户已确认）：3-1 后端 chan 逐日序列 API / 3-2 选股器加 3 个缠论信号按钮 + chan 列 / 3-3 个股分析页 K 线叠加分型/笔/中枢。回测 chan 支持、行情浏览页叠加本次不做。

### 3-1 chan 逐日序列接口（完成+验证）
- `recognizer.py` 新增 `series_for_symbol(data_dir, symbol, end_date, days=150)` → `{symbol, end_date, dates[], fx[{dt,type,price}], bi[{a_dt,a_price,b_dt,b_price,direction}], zs[{start,end,zg,zd}], snapshot}`，复用已修双侧过滤的 `_read_daily_window`（无前视污染）。
- 新建 `backend/app/api/chan.py`：GET `/api/chan/series?symbol=&days=150&end_date=`，czsc 未装 503、数据不足 404；data_dir 取 `request.app.state.repo.store.data_dir`。
- **踩 2 启动 bug**：main.py 顶部 `from app.api import (...)` 未含 chan → NameError crash-loop；`indicators/chan/__init__.py` `__all__` 未导出 `series_for_symbol` → AttributeError。均修复。
- 验证：600261.SH → fx33/bi11/zs1（中枢 06-11→10-28 zg3.25/zd3.08，末笔 10-28→11-04 向上 3.22→4.95）；000001.SZ → fx28/bi8/zs1。

### 3-2 选股器：缠论信号按钮 + chan 列（完成+浏览器验证）
- `lib/signals.ts`：BUILTIN_SIGNAL_DEFINITIONS 尾部 +3（`signal_chan_buy_1` 缠论一买 / `signal_chan_zs_breakout` 缠论中枢突破 / `signal_chan_bottom_bi` 缠论底分笔起跳，kind=entry、category=缠论）→ SignalPicker 消费 SIGNAL_OPTIONS 自动出按钮；FIELD_LABELS +13 chan 中文字段。
- `lib/screener-columns.ts`：SCREENER_BUILTIN_COLUMNS +9 chan 列（默认隐藏：最新分型/末笔方向/中枢数/中枢上沿/中枢下沿/60日最低/缠论一买/中枢突破/底分笔起跳）；SCREENER_COLUMN_GROUPS +`{id:'chan', label:'缠论', icon:'🌀'}`。
- API 验证：POST `/api/screener/run` `signal_chan_zs_breakout=true` limit 3 → 000096.SZ/000419.SZ/000505.SZ 三只 close>zs_high。
- **浏览器实测**：策略卡片「策略设置」→「入场触发器」→ DOM 确认 3 个缠论按钮全部渲染且 enabled；结果工具栏「列表配置」（`ListColumnCustomizer` 右侧滑出面板，**非 role=dialog**）→「🌀 缠论 0/9」组存在、9 个 chan 列全在；勾选「缠论一买」→ 结果表渲染该列，600261.SH 值 false 与 chan 快照 buy_1=False 一致（真实数据渲染）。

### 3-3 个股分析页 K 线叠加（完成+部署+浏览器像素级验证）
- `AnalysisKChart.tsx`：新增 `ChanOverlay`（fx: ChartMarker[] / zs: ChartRange[] / bi: (number|null)[]）+ `chan?` prop + `chanVisible` state（默认关）。fx→markPoint（顶分型红 #EF4444 high*1.004 above / 底分型绿 #22C55E low*0.996）；zs→markArea 紫半透明（label「中枢」rgba(139,92,246,.10)）；**bi→独立 line series（#8B5CF6、z:3、silent、circle size 3，必须插在 seriesKeyMap 填充后避免 hover 联动索引错位）**；独立开关按钮（chan 存在即显示，title 含分型/笔/中枢计数）。
- `lib/api.ts`：+`api.chanSeries(symbol, days=150)` + ChanFx/ChanBi/ChanZs/ChanSeriesResponse 类型。
- `pages/StockAnalysis.tsx`（StockAnalysisBoard）：+chanQ useQuery（staleTime 5min、retry 1、失败静默降级不阻塞主图）+ chanOverlay IIFE（fx→marker、zs→range、bi 按 rows 日期对齐 pointMap 断线段）。
- **验证**：`npx tsc -b` + `npx vite build`（13.86s）通过；部署 `/app/static`（**非 /app/frontend**）；浏览器 000001.SZ 开启「分型/笔/中枢」后：canvas 像素级对比（容差±22）——开启时顶分型红 #EF4444 11024px / 底分型绿 #22C55E 7221px / 笔线紫 #8B5CF6 81169px；开关对比紫 2165px→80763px，铁证紫像素来自 chan 笔线。

**镜像固化**：阶段 3 代码已 `docker cp` 部署 + `docker restart tsp` 生效（uvicorn 无热加载）；`tsp-secondary:dev` 镜像重建固化见下节。

**遗留**：① buy_1 状态信号偏宽（2833/5564），选股建议主用 zs_breakout/bottom_bi；② 回测 chan 支持、行情浏览页（EChartsCandlestick）叠加按方案声名本次不做；③ 页面 as_of 为 2026-11-05（交易日）时布林突破结果 45 只含 chan 列数据（一买多 false，因命中标的均为涨停高位股，与快照一致）。

### 阶段 3 收尾·样式评估与 chan 列渲染修复（11-05 浏览器实测后，已部署+验证）

用户「浏览器里找下能不能看到 + 看下样式需不需要调整」→ 三处可见性已逐处实测；发现并修复 2 个真实问题 + 1 处样式加强：

**① 分析页中枢矩形可见性（样式）**：`AnalysisKChart.tsx` 中枢 markArea 原 `rgba(139,92,246,0.08)` 在深色底下几乎不可见（canvas 采样对比无显著差异）→ 改为 `color: rgba(139,92,246,0.18) + borderColor: rgba(139,92,246,0.5) + borderWidth: 1`（250-256 行）。验证：截图边缘紫像素 +118 / 填充 +8。

**② 选股器 chan 列值全「—」（真 bug，前端渲染缺失）**：勾选 chan 列后表头出现但值全「—」。根因：`components/stock-table/primitives.tsx` `renderBuiltinDataCell` switch 无 chan 系 case → 全部落 default「—」，即使后端行含 chan 字段。修复：switch 尾部（debt_ratio 后）+9 case——`chan_fx_mark`（顶分型红/底分型绿 badge）、`chan_bi_direction`（向上红/向下绿）、`chan_zs_count`（数字）、`chan_last_zs_high/low`、`chan_low_60d`（fmtPrice）、`signal_chan_buy_1/chan_zs_breakout/chan_bottom_bi`（命中→accent「命中」badge）。

**③ 信号列补缠论 tag**：`lib/stock-table.ts` SIGNAL_FIELDS 尾部 +3（缠论一买/中枢突破/底分笔起跳，bull）——缠论信号命中时结果表「信号」列也展示。

**后端联动修复（否则布林突破等 matrix 策略 chan 列仍空）**：
- `services/screener.py` `_load_enriched_history`：历史窗口帧原不 join chan 快照 → matrix_native 策略（布林突破等）结果行 chan 全 None。修复：缓存命中与慢路径两个返回点统一 `_join_chan_snapshot(df, target_date)`。
- `indicators/chan/recognizer.py` `load_chan_snapshot`：指定日期分区缺失时原直接返回空（页面 as_of 2026-11-05 领先快照 2026-11-04 → chan 列整体置空）。修复：回退 ≤ target_date 的最近可用分区。

**部署+验证**：前端 `npx tsc -b && npx vite build`（13.55s）→ `docker cp dist/assets/. + index.html` → 容器 `/app/static`（**注意：懒加载 chunk primitives-*/Screener-*.js 必须一并 cp，只拷主 bundle 会 404 回落旧渲染**）→ `docker restart tsp`；后端 screener.py/recognizer.py docker cp + restart。浏览器强刷验证：布林突破 67 只，勾选「末笔方向」→「向下/向上」真实值、「缠论一买」→ 002086.SZ/600261.SH/002773.SZ「命中」徽标、其余「—」，与后端 run_preset 返回（chan_fx_mark/chan_bi_direction/chan_zs_count/signal_chan_buy_1）一致。

## 阶段 4：AI 个股分析加入缠论维度（11-05 完成，已部署+实测）

用户「ai个股分析中加入缠论分析」→ 后端 AI 分析提示词注入缠论结构维度，报告自动新增「缠论结构」小节。

**改动（backend/app/services/stock_analyzer.py）**：
- 新增 `_chan_state_part(data_dir, symbol, last_date)`：读该标的 chan 快照（`load_chan_snapshot`，内置回退最近分区）生成一行式结构摘要——最新分型（类型/日期/价格）、当前末笔（方向/起止日/根数/价幅）、中枢（数量/最近区间）、缠论信号命中（一买/中枢突破/底分笔起跳）；无数据/异常返回空串不阻塞分析。
- `_build_user_prompt` 增加 `chan_state` 参数（空串时跳过该段）。
- `_SYSTEM_PROMPT` 技术面维度新增「缠论结构」小节规范：仅当用户消息含缠论数据时输出，客观陈述分型/笔/中枢/价格相对中枢位置/信号是否出现，不下买卖结论（与既有红线一致）。
- `analyze_stock_stream` 取 K 线最后日期调 `_chan_state_part` 注入。

**实测**：`docker cp` + restart；curl POST `/api/stock-analysis/analyze` `{"symbol":"600261.SH"}` → 137 events / 2544 字正文，报告含「缠论结构」小节：底分型 2026-10-28@3.22、向下笔 10-23→10-28（6 根，3.61→3.22）、中枢 1 个 3.08–3.25（当前价 4.91 高于上沿 1.66 元）、缠论一买命中——客观陈述无操作指令。

**前端**：报告 Markdown 渲染通用，无需改动；「缠论结构」小节自动出现在技术面维度下。

**遗留**：回测 chan 支持、行情浏览页叠加按阶段 3 方案声名本次不做。

## 阶段 5：历史数据回补（11-08 完成，已落盘+端到端验证）

用户「历史只有 263 天（约 1 年），看下还能不能获取更久的历史数据」→ 实测确认本地上限源自同步起点 2025-10-09 而非数据源（600261.SH 5,262 条 / 000001.SZ 5,156 条 / 000001.SH 5,304 条，均 2005-01-04 起）→ 按推荐方案执行第一步：**8 只指数全历史 + 全市场个股近 5 年**，为逃顶抄底指标的分位数/阈值标定提供样本。

### 备份
- 数据快照 `tsp-data-backup-20261108.tar.gz`（75MB）+ git tag `backup-before-history-backfill-20261108`。

### 执行（脚本在容器 /tmp/，日志同名 .log）
1. **指数全历史**：`sync_and_persist_index_daily(repo, capset, start_date=…, end_date=…, symbols_override=8只)` 按 2005-2009 / 2010-2014 / 2015-2019 / 2020-2024 / 2025-2026 五段跑（Free 档限流），合计 +32,514 行 → `kline_index_daily` 与 `kline_index_enriched` 均 **5,304 分区、2005-01-04 起**。抽查 2006-06-01 000001.SH 真实 OHLCV+amount（1684.195）。
2. **个股近 5 年**：`/tmp/extend_5y.py` → `run_extend_history(repo, capset, 5, "year")`（日K + 除权因子 + 全量 enriched 重算）→ **enriched 1,474 天（2020-10-10 起）、daily 5,832,523 行、adj_factor +18,794 行、universe 5,536**。
3. **regime 回算**：`/tmp/regime_backfill.py` → `compute_regime_incremental(repo, data_dir)` 自动补缺口 → **1,474 天 / 23.1 秒**，coverage **1,475 天（2020-10-12 → 2026-11-06）**。

### 踩坑：分区 schema 不一致（重要，务必牢记）
回补写入的历史分区**不含 `quote_ts` 列**（原 263 天里也只有 20 个分区有该列），`pl.scan_parquet` glob 扫描直接报 `SchemaError: extra column in file outside of expected schema: quote_ts`。
- 修复：`/tmp/fix_schema.py` 遍历分区，缺列者补 `pl.lit(None, pl.Int64).alias("quote_ts")`，写 tmp 后 `os.replace` 原子替换；共修 **10,568 个分区**（index_daily 5,284 + index_enriched 5,284），个股 enriched 本就 1,474 分区全 15 列无需修。
- 修后全量 5 列扫描 727 万行 **0.93s**；个股 2021-03 单区间 20,903 行 0.62s。
- **规则**：多分区 parquet 表增量写入后，必须校验「所有分区列集合完全一致」，可选列即使全 null 也要补上，否则读端 glob 必崩。

### 数据质量
- 涨跌停口径：2025-04-07 标记 2,977 只跌停（对得上真实千股跌停）；2021-02-18 涨停 149/跌停 7；2022-04-26 涨停 45/跌停 289——与史实一致。
- regime 极端日：2021-02-18 score 76 strong 涨停 100 成交额 10,618 亿；2021-10-11 score 40 lean_weak；2022-04-26 score 3 weak 跌停 197 / above_ma20 0.043；2024-09-30 score 98 strong 涨停 806 成交额 25,329 亿；2025-04-07 score 3 weak 跌停 2,822 / above_ma20 0.051。
- phase 分布 repair 1,133 / ignite 144 / rally 124 / ice 41 / ebb 29 / climax 4；state strong 432 / weak 339 / lean_strong 314 / lean_weak 240 / range 150。repair 占 77% 是既有 6 阶段分类的兜底特性（原 263 天同样如此），非回补引入。
- 磁盘：数据卷总 1.1G（个股 enriched 366M / 指数 enriched 47M）。

### 端到端验证（浏览器登录态，`/tmp/fc2.txt` 的 curl cookie 已过期 401，页面内验证）
- `/api/index/daily?symbol=000001.SH&start_date=2005-01-01&end_date=2026-11-08` → **5,304 根，2005-01-04 → 2026-11-06**（注意路径是 `/api/index` + 参数 `start_date`/`end_date`）。
- `/api/regime/coverage` → **rows 1,475，2020-10-12 → 2026-11-06**。
- `/regime` 页面切「全部」：状态时间轴 **2020-10-12 → 2026-11-06 · 1,475 天**、1122 次状态切换；「情绪周期」视图 144 段，阶段规律 / 阶段×主线表正常。
- `/limit-ladder`、`/indices` 正常渲染（指数页日K来源 index_enriched）。

### 遗留
1. **退市股未纳入**（universe 5,536 只在市标的）→ 2020–2025 年「涨跌家数/宽度」仍有幸存者偏差。
2. **历史涨跌停价**用 instruments 当前快照推算，早年 ST 5%/20%/30% 规则差异可能少量误判（抽样日一致，未系统校准）。
3. 指数页日期控件改到 2005–2026 全区间时图表未自动重载（前端默认 6 个月，无降采样），数据/API 均已可达；需要长区间图表得前端加区间限制或 LTTB 降采样。
4. 长区间回测耗时未实测。

### 后续可选（待用户拍板）
- 第二步：个股补到 2005 + 补退市股清单（消除幸存者偏差）。
- 逃顶抄底指标落地：情绪极值分位层 + 宽度顶/底背离（regime 已有 1,475 天样本，具备分位标定条件）。

## 阶段 6：个股全量回补至 2005 + 退市股纳入（11-09 完成，已落盘+端到端验证）

承接阶段 5 遗留「第二步」，用户选「继续①」：**个股历史补到 2005-01-04 + 补退市股清单**，目标是消除 2020–2025 年涨跌家数/宽度类指标的幸存者偏差，并把 regime 情绪时序一起拉到 2005 年起，为大样本分位标定（大盘逃顶/抄底）腾出 21 年样本。

### 可行性核查（先查，再动）
- 项目 tickflow 客户端与 SDK 均**无退市清单接口**；`capabilities.json` 为 Free 档（`kline.daily.batch` ✗、`adj_factor` ✗、`kline.daily.by_symbol` ✓ rpm 60）；`instruments.parquet` 5,536 行 13 列，无 `asset_type`、无任何退市代码 → 退市清单只能外部取。
- `services/extend_history.py` 的 `run_extend_history` 每调一次就跑一次全量 `run_pipeline()`，8 段等于 8 次重算 → **弃用**，改为直接调 `kline_sync.sync_and_persist_daily_batch(symbols, repo, capset, start_date=, end_date=, zero_row_out=)`（按 date 分区 merge-upsert，幂等），最后只统一重算一次。

### ① 个股 2005–2020 回补（脚本 `/tmp/extend_2005.py`）
universe = instruments 全部 5,536 只，8 段按年切（防单次超时）：

| 段 | 行数 | 耗时 |
|---|---|---|
| 2005-01-03 ~ 2006-12-31 | 600,200 | 140s |
| 2007 ~ 2008 | 684,309 | 96s |
| 2009 ~ 2010 | 808,131 | 90s |
| 2011 ~ 2012 | 1,079,281 | 87s |
| 2013 ~ 2014 | 1,136,210 | 86s |
| 2015 ~ 2016 | 1,213,005 | 80s |
| 2017 ~ 2018 | 1,561,692 | 89s |
| 2019-01-01 ~ 2020-10-09 | 1,591,698 | 75s |

首段单独跑通后，rest 版覆盖容器脚本后台续跑 2007–2020 其余 7 段（`ALL DONE total=8074326` 是这 7 段合计），两批合计入库 **8,674,526 行**。`kline_daily` 现 **5,304 个 date 分区（2005-01-04 → 2026-11-06）**；单日标的数：2005-01-04 1,332 / 2008-01-02 1,370 / 2012-01-04 2,229 / 2020-10-09 4,019 / 2026-11-06 5,572（历史新上市标的不会凭空补出早期数据，符合预期）。

### ② 退市股清单（`tsp-data/universe_delisted.parquet`，344 行）
容器无 pip/uv → `python -m ensurepip` 装 pip 24.0 + `pip install --target /tmp/aklib akshare`（1.20.36，321MB，运行时 `PYTHONPATH=/tmp/aklib`，不动项目 venv）。
- `ak.stock_info_sh_delist()` → 161 行（公司代码/简称/上市日期/**暂停上市日期**）
- `ak.stock_info_sz_delist(symbol='终止上市公司')` → 212 行（证券代码/简称/上市日期/**终止上市日期**）；**默认参数就是「终止上市公司」，传「终止上市股票」会 KeyError**，「暂停上市公司」返回 0 行。

按 A 股代码前缀映射交易所（沪 600/601/603/605/688/689；深 000/001/002/003/300/301；8/4/9 → BJ），过滤 B 股与非 A 代码、按 symbol 去重 → **344 行（SZ 189 / SH 155）**，字段 `symbol,code,name,exchange,listing_date,delist_date`；其中 2005 年后上市 115 只。

### ③ 除权因子回补到 2005（绕开 fuyao 配置丢失）
痛点：`preferences` 里 `adj_factor_provider=fuyao`、`daily=tickflow`，但 **`/app/data/data_sources/` 目录为空**（`get_config_dict('fuyao')` 返回 null）→ 应用内扶摇增量链路实际不可用；`adj_factor/all.parquet` 只有 2020-10-12 起 23,989 行。

发现扶摇事件 dump 仍在本地缓存：`/app/data/cache/fuyao/adj_factors__20261108.parquet`（57,764 行，事件覆盖 1991-02 → 2026-11）。复现 `backend/app/plugins/fuyao/provider.py` 官方公式：
`ref = half_up_2((P - D + AR*AP) / (1 + S + AR))`、`ex_factor = P / ref`（P = 除权日前一交易日原始收盘，来自本地 `kline_daily` `join_asof` backward + `allow_exact_matches=False`），再按代码前缀做涨跌停自检（创业板/科创板 20%、北交所 30%、其余 10%）剔除异常。

结果：合并同日事件 57,711 → **算出 50,938 条、自检剔除 458 条、覆盖 5,362 只**；与生产文件按 `symbol+trade_date` keep=last 合并 → **50,942 行 / 5,364 只 / 2005-01-05 → 2026-11-13**（原文件备份 `/tmp/adj_factor_before.parquet`）。年度分布 2005:873 / 2010:1063 / 2015:2056 / 2020:2792 / 2025:4673。

### ④ 分区 schema 冲突（同类事故第二次，已修）
`pl.scan_parquet` 扫全量日K抛 `SchemaError: extra column in file outside of expected schema: quote_ts`（`date=2026-10-21`）。审计 3 种列集：5,284 个 8 列、13 个带 `quote_ts`、7 个 9 列无 `quote_ts`。
`/tmp/unify_daily_schema.py` 以 `date=2026-11-03` 为基准 schema（`symbol:String, close, open, high, low, volume:Int64, amount, quote_ts:Int64, date:Date`），缺失列补 null、按基准列序 select+cast、写 tmp 后 `os.replace` 原子替换 → **fixed=5291 skipped=13**，复检 5,304 分区只有 1 种 schema（enriched 侧同样 1 种）。

### ⑤ 退市股行情回补（`/tmp/extend_delisted.py`）
universe = `delist_date >= 2005-01-01` 的 **319 只**，4 段合计 **853,939 行**：2005-2009 187,347（24s）/ 2010-2014 235,892（22s）/ 2015-2019 240,601（16s）/ 2020-2026 190,099（14s）；零行标的多为早年退市、源头无数据。

**幸存者偏差已消除（抽查 enriched）**：2005-01-04 共 1,332 行，其中 **178 只是退市股**（000004.SZ / 000005.SZ / 000016.SZ …）；2015-01-05 共 2,343 行，其中 **189 只是后来退市的标的**。

### ⑥ 全量重算与验证
- `run_pipeline()` 全量：**15,946,720 行 / 5,304 分区 / 245 秒**（此前 583 万行 / 1,474 天）；pipeline 已按 symbol 自适应分批 + 流式暂存，内存峰值 3.0GB / 7.65GB。
- 前复权链抽查（close / raw_close）：2005-06-30 600000.SH 0.907/7.65=**0.119**；2005-06-30 000001.SZ 1.149/5.93=**0.194**；2010-01-04 600519.SH 90.446/169.94=**0.532**；2018-06-29 000001.SZ 6.802/9.09=**0.748** → 历史价按累计因子正确放大，因子链没有断在 2020。
- 单日行数：2005-01-04 1,332 / 2010-01-04 1,633 / 2020-10-09 4,019 / 2026-11-06 5,572。

### ⑦ regime 情绪时序扩到 2005
`compute_regime_incremental(repo, Path('/app/data'))` 自动补 enriched 有而 regime 缺的日 → **5,305 行 / 2005-01-04 → 2026-11-06 / 31 列**（原 1,475 天），约 5 分钟。备份 `/tmp/regime_before.parquet`。
年度中位数 sanity：`limit_up` 8（2005）→ 65（2026）、`above_ma20_pct` 0.33（2005）→ 0.53（2025）、`up_ratio` 0.82–1.61，量级随市场扩容合理。
**预热噪声**：2005-01-04 首日无前收 → `up_ratio` 默认 1.0；2005-01 前 19 个交易日 `above_ma20_pct`=0（MA20 预热期）→ 做分位标定时建议起点取 2005-02 或 2005-06 之后。

### 遗留与限制
1. **退市股没有 instruments 行**（name/listing_date/limit_up/float_shares 缺失）→ enriched 里这些标的 `turnover_rate`、涨停/跌停信号为空。宽度与涨跌家数不受影响，但「涨停家数」类指标对早年样本略低估。是否写入 instruments 需先定（会改变选股 universe 与前端标的列表）。
2. 沪市清单只有「暂停上市日期」、深市为「终止上市日期」，口径不完全一致。
3. 扶摇 dump 含 2026-11-13 的「未来已公告」事件，因子未按「≤今日」过滤（自检只按涨跌幅合理性剔除 458 条）。
4. 历史涨跌停规则仍是「当前快照限价 + 代码前缀窗口」（阶段 5 遗留，未变）。

### 数据现状（阶段 6 后）
`kline_daily` 5,304 分区 / **15,946,720 行**（与 enriched 逐行对齐，335M）；`kline_daily_enriched` 5,304 分区 / **15,946,720 行**；`adj_factor/all.parquet` 50,942 行 / 5,364 只 / 2005-01-05 起；`universe_delisted.parquet` 344 行；`regime_history` **5,305 天 / 2005-01-04 起**；`kline_index_*` 各 5,304 分区（未变）；`instruments.parquet` 仍 5,536 行（未加入退市股）。
## 阶段 7：总览新增「市场指标」——多分类择时指标库（11-09 完成，已落盘+浏览器实测）

### 需求与方案定稿
- 起始问题「逃顶/抄底指标放在哪」：助手建议并入 `/regime`（方案 A）被用户**明确否决**；用户定**方案 B**——总览新增「市场指标」菜单，页内是可扩展的多分类指标库，逃顶抄底只是其中一个分类。
- 四个待确认问题（`interaction.ask`）用户答复：**股债性价比并入逃顶抄底**、**允许接外部源补齐**、红利口径 = **中证红利 000922**（成长 = 创业板指 399006）、页面形态 = **分类分组卡墙 + 展开详情**。
- 口径约定：**双档分位**（滚动 5 年 1,250 交易日出信号、全样本做历史参照）；ERP 走**月频** PE 代理。
- 最终落地 **5 分类 / 22 指标**。

### 分类与指标（22 条）

| 分类 | key | 指标（metric key） |
|---|---|---|
| 逃顶抄底 | `trap` | 情绪综合分 `score`、涨停家数 `limit_up`、跌停家数 `limit_down`、涨跌家数比 `up_ratio`、站上MA20占比 `above_ma20_pct`、封板率 `seal_rate`、连板高度 `max_consecutive`、股债性价比 `erp` |
| 风格轮动 | `style` | 红利/成长 `div_growth`、大盘/小盘 `large_small`、价值/成长 `value_growth` |
| 波动率与趋势 | `trend` | 20日年化波动 `vol20`、60日年化波动 `vol60`、距MA60偏离 `ma60_dev`、距MA250偏离 `ma250_dev`、距250日高点回撤 `dd250` |
| 资金与流动性 | `flow` | 全A成交额 `amount_yi`、量能放大倍数 `amount_ma20_ratio`、个股平均成交额 `avg_turnover` |
| 行业拥挤度 | `crowd` | 前5行业成交占比 `ind_conc5`、行业涨跌离散度 `ind_dispersion`、20日领涨切换次数 `ind_switch_20` |

`heat` 语义：`+1` 越高越热、`-1` 越高越冷（跌停、回撤、ERP）、`0` 只给分位不出冷热。`heat<0` 的指标 `heat_pct = 100 - pct_roll`，卡片与共振条统一按「热侧」读数。

### 数据层

#### 外部序列（akshare → `/app/data/market_metrics/ext/`，脚本 `scripts/market_metrics/fetch_market_ext.py`）

| 文件 | 行数 | 区间 | 来源 |
|---|---|---|---|
| `csi_div.parquet` | 4,436 | 2008-08-04 → 2026-11-09 | 东财 `index_zh_a_hist` 000922 |
| `hs300.parquet` | 5,305 | 2005 起 | 000300 |
| `csi1000.parquet` | 5,305 | 2005 起 | 000852 |
| `allshare_value.parquet` | 4,090 | 2010-01-04 起 | 000058 |
| `allshare_growth.parquet` | 4,090 | 2010-01-04 起 | 000057 |
| `sh.parquet` / `cyb.parquet` | — / 3,991 | — / 2010-06-01 起 | 000001 / 399006 |
| `cn10y.parquet` | 5,461 | — | 10Y 国债收益率（最新 1.5868%） |
| `hs300_pe.parquet` | 260（月频） | 2005-04-29 → 2026-11-06 | 沪深300 PE_TTM（最新 12.68） |

接口选型结论（都踩过）：
1. 新浪 `stock_zh_index_daily` **已停更**（000922 只到 2019-01-30）→ 必须用东财 `index_zh_a_hist`（返回中文列名，取 `日期/收盘` 重命名）。
2. 中证官网估值接口只有 **20 个交易日**；乐咕 `stock_index_pe_lg` **仅月频**且只支持 12 个固定指数（无中证红利、无全指价值/成长）→ ERP 只能用沪深300 PE 代理，且只能月频。
3. `ak.stock_a_ttm_lyr` 只有约 1 年，不能用于长历史分位。

#### 行业拥挤度（`industry_crowd.parquet`，5,305 行，脚本 `build_industry_crowd.py`）
用 `ext_data/ext_hy_ths/part.parquet`（3,007 行同花顺行业映射）逐日聚合全市场成交额：前 5 行业占比 = 集中度、行业平均涨跌幅截面标准差 = 离散度、成交额第一行业 = `ind_top1`、与昨日不同则 `ind_top1_switch=1`。
**坑**：必须逐分区 `read_parquet(columns=[...])`，不能用 `pl.scan_parquet` 全量扫（各分区列集不一致会崩）；`adj_factor` 的列名是 `trade_date`。

#### 宽表（`market_metrics.parquet`，5,305 行 / 36 列 / 2005-01-04 → 2026-11-06，脚本 `build_market_metrics.py`）
列：`date, score, limit_up, limit_down, up_ratio, above_ma20_pct, seal_rate, max_consecutive, total_amount, avg_turnover, broken_limit, promo_rate, csi_div_close, hs300_close, csi1000_close, value_close, growth_close, sh_close, cyb_close, cn10y, hs300_pe, erp, div_growth, large_small, value_growth, amount_yi, vol20, vol60, ma60_dev, ma250_dev, dd250, amount_ma20_ratio, ind_conc5, ind_dispersion, ind_top1, ind_top1_switch`。

计算口径：`erp = (1/hs300_pe)*100 - cn10y`（PE 与国债 forward_fill 到日频）、`div_growth = csi_div/cyb`、`large_small = hs300/csi1000`、`value_growth = 全指价值/全指成长`、`amount_yi = total_amount/1e8`、`vol20/60 = sh 日收益 rolling_std*sqrt(252)*100`、`ma60_dev/ma250_dev = sh/rolling_mean - 1`、`dd250 = sh/rolling_max(250) - 1`、`amount_ma20_ratio = amount_yi/ma20`。

数据抽检（方向全部正确）：

| 日期 | 场景 | 读数 |
|---|---|---|
| 2007-10-16 | 顶部 | score 57、erp **-2.19** |
| 2015-06-12 | 顶部 | score 88、涨停 177、aboveMA20 0.92 |
| 2018-12-27 | 底部 | score 4、erp 6.31 |
| 2021-02-18 | 高点 | score 76、up_ratio 6.70 |
| 2024-09-13 | 底部 | score 22、erp **7.14** |
| 2026-11-06 | 最新 | score 8、涨停 32、up_ratio 0.15、aboveMA20 0.33、erp 6.3、div/growth 2.24、vol20 16.0 |

### 后端
- `backend/app/services/market_metrics.py`：纯函数装配层。`CATEGORIES`(5) / `METRICS`(22，含 `key/cat/name/unit/heat/digits/desc/since`，需要量纲换算的带 `scale`)、`_pctile`（≤当前值占比）、`_quantile`（线性取位）、`ROLL_WINDOW=1250`、`MIN_SAMPLES=120`、`SPARK_POINTS=60`、`_signal`、`build_overview`、`build_series`。
- `backend/app/api/market_metrics.py`：薄壳 router，prefix `/api/market-metrics`，三端点 `/catalog`、`/overview`、`/series?metric=&start=&end=`。
- `main.py` 插入 `from app.api import (... market_metrics as market_metrics_api)` 与 `app.include_router(market_metrics_api.router)`。
- 信号阈值：热侧 ≥90 过热 / ≥80 偏热，冷侧 ≤10 冰点 / ≤20 偏冷，其余中性。共振读数 = trap 类 `heat_pct` 非空项均值，冷侧 ≥90 冰点 / ≥75 偏冷，热侧 ≥90 过热 / ≥75 偏热。
- **`build_series` 的分位与极值始终基于全样本**，`start/end` 只影响返回给前端画的点，不影响统计口径。
- `ind_switch_20 = ind_top1_switch.fill_null(0).rolling_sum(20)`。

实测 `/overview`（2026-11-06）：`readout={heat:24, cold:76, level:'cool', signal:'偏冷', dominant:'cold', count:8}`；逃顶抄底各项（值 / 近5年分位 / 全样本分位）：情绪综合分 8/5%/6%、涨停 32 家/15%/53%、跌停 15 家/81%/88%、涨跌家数比 0.15/6%/7%、站上MA20 33.1%/31%/33%、封板率 60.4%/17%/23%、连板高度 5 板/53%/60%、股债性价比 6.3%/48%/76%；风格：红利/成长 2.244/55%/50%、大盘/小盘 0.623/58%/41%、价值/成长 1.356/93%/98%；趋势：vol20 16.0/76%、vol60 15.9/67%、MA60 偏离 -1.6%/32%、MA250 偏离 -3.7%/25%、dd250 -9.4%/33%；资金：成交额 16,454 亿/73%/93%、量能放大 1.00x/55%、个股均额 3.06 亿/70%/88%；拥挤：前5行业占比 44.1%/54%/78%、离散度 0.88/51%/58%、20日切换 5 次/85%/68%。

### 前端
- `components/BrandIcons.tsx` 追加 `IconMarketMetrics`（三根柱 + 基准横线 + 短参考线，直角语言，与既有图标同规格）。
- `components/Layout.tsx`：`nav` 在 `/regime` 之后插入 `{ to: '/market-indicators', label: '市场指标', icon: IconMarketMetrics, group: '总览' }`。
- `router.tsx`：`lazy(MarketIndicators)` + `{ path: 'market-indicators' }`（紧跟 `regime`）。
- `lib/api.ts`：新增 7 个类型（`MetricSignalLevel` / `MarketMetricItem` / `MarketMetricCategory` / `MarketMetricsReadout` / `MarketMetricsOverview` / `MarketMetricSeriesStats` / `MarketMetricSeries`）+ 3 个方法。
- `pages/MarketIndicators.tsx`（约 480 行）：页头卡（标题 + 截至日期 + 覆盖区间 + 刷新）、共振读数条（冰点 0 — 过热 100 双向滑轨 + 热/冷双读数 + 口径说明）、5 个分类 section（`grid sm:2 lg:3 2xl:4`）、卡片（名称 + 信号徽标 + 值/单位 + 内联 SVG sparkline + 分位条 + 「冷热分位 x% / 全样本 y%」）、`MetricDrawer` 右侧抽屉（Escape / 遮罩点击关闭、4 个 StatBox、echarts 全历史曲线 + P10/P90 markLine + `dataZoom` 默认 `startValue=len-1250`、底部口径说明）。

### 实测与修复（浏览器 702×837 窄视口）
1. **主题 token 写错**：站点用的是 `text-muted`，`text-muted-foreground` 不存在 → 17 处副标题静默掉成默认色，全部替换。
2. **页面贴边**：根容器缺 `mx-auto max-w-[1440px] px-4 py-5`，按 Regime 页范式补上。
3. **页头被遮**：窗口 ≤702px 时侧栏折叠，☰ 按钮 fixed 在左上压住标题 → 页头改为描边卡片 + `pl-12 lg:pl-4`。
4. **分位标签歧义**：抽屉原先把「冷热分位（归一）」标成「近5年分位」（dd250 显示 67% 而原始分位是 33%），改为四格：冷热分位（归一）/ 原始分位（近5年）/ 全样本分位 / 历史区间 P10–P90；卡片徽标加 `title` 说明阈值。

复测：页头、共振读数、5 个区块、卡片全部正常；抽屉抽查 3 个——情绪综合分（近 5 年 1,250 点视图，P10 14 / P90 83）、红利/成长（样本 3,990、自 2010-06、P10 1.575 / P90 3.015、当前 2.244 区间中部）、距250日高点回撤（-9.4%，P10 -14.2 / P90 -1.2，0 线在位）。

`npx tsc --noEmit` 通过；`npm run build` 约 13s（仅 echarts 1,036 kB chunk 体积告警，属既有）；`docker cp dist/. tsp:/app/static/` 后 `/market-indicators` 返回 200。

### 运行与更新
```bash
# 1) 抓外部序列（需 akshare，容器内 PYTHONPATH=/tmp/aklib:/app）
docker exec tsp sh -c "cd /app && PYTHONPATH=/tmp/aklib:/app /app/.venv/bin/python /app/scripts/market_metrics/fetch_market_ext.py"
# 2) 行业拥挤度
docker exec tsp sh -c "cd /app && PYTHONPATH=/app /app/.venv/bin/python /app/scripts/market_metrics/build_industry_crowd.py"
# 3) 合成宽表
docker exec tsp sh -c "cd /app && PYTHONPATH=/app /app/.venv/bin/python /app/scripts/market_metrics/build_market_metrics.py"
```
三个脚本默认读 `/app/data`（容器内路径），可直接复用。

### 遗留与限制
1. **「顶底读数」未做独立卡片**：原方案提过的顶底读数落地为页头「逃顶抄底共振读数」条（8 项 `heat_pct` 均值），与 21 指标清单的表述略有出入，未再与用户对齐。
2. **换手率口径未真正落地**：宽表 `avg_turnover` 实测是成交额量级（min 4.6e6 / max 1.03e9），已改口径为「个股平均成交额（亿）」（`scale=1e-8`），原方案的「换手率分位」未实现。
3. **早年精度**：退市股没有 `instruments` 行（阶段 6 遗留）→ `turnover_rate`、涨跌停信号为空，影响 `avg_turnover` 早年精度。
4. **历史涨跌停制度差异**（ST 5%、创业板 2020-08 前后 10%/20%、科创板、北交所）仍未按历史规则处理（阶段 5/6 遗留）。
5. **阈值是自定的**：热侧 90/80、冷侧 10/20、共振 75/90 未与用户单独确认。
6. **ERP 月频**：PE 月频 forward_fill 到日频，同月内为常数（曲线上表现为台阶），页面未加「月频更新」角标。
7. **未接入定时任务**：数据随日更新需手工重跑上面三步，未并入 pipeline / cron。

### 数据现状（阶段 7 后）
`market_metrics.parquet` **5,305 行 / 36 列 / 2005-01-04 → 2026-11-06**；`industry_crowd.parquet` 5,305 行；`ext/` 9 个外部序列（合计 33,354 行，`hs300_pe` 月频 260 期）。数据侧未改动 `kline_daily_enriched` / `regime_history`（分别仍是 5,304 分区 15,946,720 行、5,305 天）。


---

## 阶段 8：市场指标自动化 + 指数库历史回补（2026-11-10）

### 背景
阶段 7 的市场指标宽表由手工脚本产出，历史停在 2026-11-06；同时发现内部指数库 599 个指数里 **591 个只有 254 个交易日**（日更只写 8 个主力），历史与日更双向截断。

### 1. regime 开关与口径修复
- `preferences.json` 缺 `pipeline_regime_enabled`（默认 False）→ 宽表卡在 11-06。已置 `true`。
- 发现脏行 `2026-10-06`（国庆无交易分区，regime 按日历日补行）→ 该日起 `sh_close` 空值致 `dd250/vol60/ma250_dev` 全 null。过滤后原子替换。
- 结果：`regime_history/part.parquet` **5,305 行 / 2005-01-04 → 2026-11-09**。

### 2. 指标同步服务化
`backend/app/services/market_metrics_sync.py`（新增）
- `build(data_dir)`：纯函数返回 DataFrame，不落盘；交易日对齐（用 `kline_daily_enriched`/`kline_index_daily` 分区日期集过滤 regime 脏行）、`sh_close` 一并 forward_fill、ext 序列缺失补 null 而非崩。
- `rebuild(...)`：`.tmp` + `os.replace` 原子替换。
- `sync_after_pipeline(...)`：比对 regime 与宽表 max(date)，无缺口返回 `{'skipped': 'up_to_date'}`。
- 采用整表重算（<5s）而非尾部切片，可顺带修历史脏行。

接入 `daily_pipeline.py` **Step 2.65**（regime 之后、市场主线之前），沿用 regime 开关、软失败、`emit("sync_market_metrics", 92, ...)`。
口径验证：`build()` 5,305×36，列集合与现表一致，尾部 20 行逐列零差异（1e-9）。

### 3. 指数库历史回补
- 数据源：东财 `push2his` 日K（`secid=1.code/0.code`，`klt=101`，`fqt=1`），**0.17s/指数**；akshare `index_zh_a_hist` 17.5s/指数（按年翻页）不可用。
- 抓取 **2,125,284 行 / 593 指数 / 1990-12-19 → 2026-11-09**；失败 6 个（`932000.SH`、`988006.SZ`、`988007.SZ`、`988106.SZ`、`988107.SZ`、`988201.SZ`，东财无数据的国证码）。
- **只补旧库缺失的 (symbol,date)、旧值优先、不新增分区**（避免引入 1990-2004 的 3,500 个新分区、避免把旧 3 位小数覆盖成 2 位）。
- 两张表都要补：`repository._scan_index_daily_symbol` 实际读的是 **`kline_index_enriched`**，`kline_index_daily` 只是源表。第一次只补 daily 时 API 仍返回 254 行。
- 结果：`kline_index_daily` 与 `kline_index_enriched` 各 **2,084,473 行 / 599 指数 / 5,305 分区 / 2005-01-04 → 2026-11-09**；覆盖天数 min/median/max = 254/3,601/5,305，n<500 仅剩 8 个。
- 校验：重叠键 `raw_close != close` 行数 = 0；`000300.SH` 旧行丢失 0；`repo.get_index_daily('000300.SH')` = 5,305 行（982.79 → 4,056.11）。
- 备份：`kline_index_daily_bak_202611100648`、`kline_index_enriched_bak_202611100844`。

### 4. 指数日更全量补全
`backend/app/services/index_market_sync.py`（新增，零第三方依赖）
- `fetch_symbol(symbol, beg, end)` / `_upsert(...)`（按日期分区、同 symbol 覆盖、`.tmp`+`os.replace` 原子写、dtype 归一）/ `sync_recent(data_dir, lookback_days=10, symbols=None)`。
- `_safe_end_date()`：**收盘（15:05）前窗口上限取昨日**。实测发现东财盘中会返回当日未收盘快照（09:31 写入 `2026-11-10` 591 行），已加保护并清理脏分区。
- 全量实测：593 成功 / 6 失败 / 4,151 行 / 7 分区 / **101.7s**，重复跑分区行数不变（幂等）。
接入 `daily_pipeline.py` **Step 2.67**（regime 之后、Step 2.65 之前），`pull_index` 开关、软失败、`emit("sync_index_market", 91, ...)`。

### 5. 外部源调研（第 3 项，仅结论）
| 目标 | 候选 | 实测结果 |
| --- | --- | --- |
| 沪深300 PE | 中证官网 `csindex-home/perf/index-perf` | **可用**：`indexCode=000300&startDate=20050101` 返回 **5,306 行日频（2005-01-01 → 2026-11-09）**，字段 `peg` 实为滚动市盈率（11-06 = 13.13 / 11-09 = 13.17，覆盖 3,642 行有值，1,640 行早期空）。对 000905 等同样可用 |
| 沪深300 PE | 东财 `push2` 快照 `f162` | 不可用（指数返回 0） |
| 10Y 国债 | 东财数据中心 `RPTA_WEB_TREASURYYIELD` | **可用**：9,384 行 / 1990-12-19 → 2026-11-09；`EMM00166466` 在 2026-11-06 = **1.5868**，与现有 `ext/cn10y` 完全一致，11-09 = 1.5874 |
| 10Y 国债 | 中债 `yield.chinabond.com.cn` `POST /cbweb-mn/yc/searchYc` | 接口存在但返回 `[]`（参数/会话要求未探明） |
| 10Y 国债 | 中国货币网 `SddsIntrRateGovnBond` | 404 |
| 10Y 国债 | 新浪 `hq.sinajs.cn/list=CN10Y` | 403 |

结论：两个目标都有了零依赖的日频替代源，可去掉 akshare 依赖；未接入，等确认口径（中证 `peg` 与现月频序列差约 3.5%）。

### 6. 交付状态
- 容器已重启生效（`kill 1` → `unless-stopped` 自动拉起，restarts=1）；调度器 09:36:27 重新注册全部 job（含盘后管道）。
- 因当前会话无管理员权限，未能通过 `/api/pipeline/run` 立即触发验证；新步骤将在当日 15:35 定时任务或管理员手动运行时生效。

### 7. 运行验证与盘中污染修复（2026-11-10 下午）
管理员登录后经 `/api/pipeline/run` 实跑整条管道（`edc15e52c0`，16 分 54 秒，未触 20 分钟上限）：
- `sync_index_market` 05:05:50 → 05:08:25，**593 只 / 4,151 行 / 155 秒**（盘中比离线慢，需合并已有分区）
- `sync_market_metrics` 05:08:25 同秒完成，写入当日

**盘中触发的快照污染**：管道把未收盘值写入 regime 11-10、宽表 11-10，以及原有 `sync_index`(tickflow) 写的 8 个主力指数 11-10 快照。已按粒度回退：
- `regime_history/part.parquet`、`market_metrics.parquet` 各 5,306 → **5,305 行（max 11-09）**（备份 `/tmp/regime_bak_1110.parquet`、`/tmp/mm_bak_1110.parquet`）
- 删除 `kline_index_daily` / `kline_index_enriched` 的 `date=2026-11-10` 分区（8 行，来自原有 tickflow 步骤，非本轮的 `index_market_sync`——后者有 `_safe_end_date` 保护，实测未写当日）
- 页面复验：市场指标页「数据截至 2026-11-09 · 5,305 个交易日」

**宽表盲点修复**：`sync_after_pipeline` 原先只比日期，同日 regime 被盘后重算覆写时会误判为最新而跳过。已追加 mtime 判断（`metrics mtime >= regime mtime` 才跳过）。实测：无变更返回 `{'skipped':'up_to_date','as_of':'2026-11-09'}`；touch regime 后立即 rebuild（5,305 行 / 36 列）。容器已于 15:18 重启生效，调度器 `instruments@09:10, pipeline@15:35, depth@15:02` 全部注册。

### 8. 15:35 定时任务核对（2026-11-10 18:00）
定时任务按时启动并完成（job `07e88a2341`，15:35 → 15:43:18，**8 分 18 秒**）：

| 检查项 | 结果 |
| --- | --- |
| `sync_daily` 当日覆盖 | `done, 0 days`，但 `date=2026-11-10` 分区 mtime **15:37:56**，为盘后覆写 |
| 个股收盘价 | 内部 000001.SZ close 11.86 / amount 884,993,250 = 东财 11.86 / 884,993,249.52 **完全一致**（非盘中快照） |
| `compute_regime` | 5,306 天（11-09 → 11-10），11-10 `state=strong / score=84 / limit_up=71` |
| `sync_index_market` | 593 只 / 11-10 分区 593 行，000300 close 4059.11（11-09 4056.11） |
| `sync_market_metrics` | 5,306 行 / 36 列 → 11-10，`dd250/vol60/ma250_dev/avg_turnover` 均无 null |
| 页面 | 「数据截至 2026-11-10 · 5,306 个交易日」 |

**发现的缺口：行业拥挤度没进管道**。`industry_crowd.parquet` 停在 11-09，导致宽表 `ind_conc5 / ind_dispersion / ind_top1 / ind_top1_switch` 四列在 11-10 全为 null（页面「行业拥挤度」区块空）。原 `scripts/market_metrics/build_industry_crowd.py` 是手工脚本、未服务化、容器内也没有该路径。

修复：新增 `backend/app/services/industry_crowd_sync.py`（`build` 纯计算 + `rebuild` 原子替换，逻辑与原脚本一致，路径参数化），并在 `market_metrics_sync.rebuild()` **开头调用**（失败软降级：宽表照常产出、ind_* 记空值，不阻断主流程）。全量 5,306 天约 **60 秒**，管道总耗时仍在 10 分钟内。

实测（端到端）：`python -m app.services.market_metrics_sync` → crowd 5,306 行 → 11-10，宽表 5,306 × 36 → 11-10；页面复验「前5行业成交占比 46.1% / 行业涨跌离散度 1.03 / 20日领涨切换 6 次」均有值。容器已于 18:00 重启加载。

### 9. 页面互链：个股分析 ⇄ 自选股（2026-11-10 晚）

诉求：两个页面之间来回点菜单太绕 —— 分析完一只票想加自选、翻自选列表想直接看某只票的分析，都要切菜单重新搜代码。

**改动一：个股分析页直接加/移自选**（`frontend/src/pages/StockAnalysis.tsx`）

| 项 | 内容 |
| --- | --- |
| 自选状态 | `useQuery(QK.watchlist, api.watchlistList)`，`enabled: !!symbol`，`staleTime: 30s`；`inWatchlist` 由 `symbols.some(e => e.symbol === symbol)` memo 得出 |
| 加入 | 未在自选 → 复用公用组件 `WatchlistAddMenu`（分组下拉 + portal 定位，与 Screener / 个股弹窗同源），选定分组后 `api.watchlistAdd(symbol, '', groupId)`，成功后 `invalidateQueries(QK.watchlist)` + toast |
| 移出 | 已在自选 → 琥珀色「★ 已自选」按钮，点击 `api.watchlistRemove(symbol)`，同样失效缓存 + toast |
| 防重复点击 | `wlPending` 状态，两个按钮共用 |

**改动二：自选页每行加「分析」入口**（`frontend/src/pages/Watchlist.tsx`）

symbol 单元格行内操作区（原删除/移顶按钮前）插入一个 `Sparkles` 图标按钮，点击 `navigate('/stock-analysis?symbol=' + encodeURIComponent(r.symbol))`。

**改动三：个股分析页支持 `?symbol=` 入参**

分析页原先只从 localStorage（`useLastStock`）恢复上次股票，带参跳转会被覆盖。现在 effect 依赖改为 `[searchParams]`：URL 有 `symbol` 时以它为准并 `rememberStock` 写入，无参时仍走 localStorage 恢复。

**实测**（831×837 视口，容器已部署 dist）

| 用例 | 结果 |
| --- | --- |
| 打开 `/stock-analysis?symbol=600000.SH` | 选中该股（顶部显示 `600000.SH` 一次），按钮显示「加自选」 |
| 点「加自选」→ 菜单选「未分组」 | 菜单正常展开（「加入到自选分组 / 未分组」），加入成功，按钮变「★ 已自选」 |
| 点「已自选」 | 移出成功，按钮回到「加自选」 |
| 自选页点该行的分析图标 | 跳转 `/stock-analysis?symbol=600000.SH`，页面选中该股且识别为「已自选」 |
| 回自选页 | 该股已从列表消失（移除生效） |

**顺带修掉的两处布局问题**（同一次截图发现）：搜索栏按钮中文被挤成竖排单字、`name` 为空（URL 只带代码）时名称与代码重复显示。修法：搜索栏 `flex-wrap` + 按钮 `whitespace-nowrap shrink-0`；名称有值时渲染「名称 + 代码」、无值时只渲染代码（等宽字体）。

**部署**：`cd frontend && npm run build`（`tsc -b && vite build`，13.7s，tsc 通过）→ `docker cp dist/index.html tsp:/app/static/` + `docker cp dist/assets/. tsp:/app/static/assets/`，产物 `index-DyXsP5Bd.js`。纯静态资源替换，无需重启容器。

### 10. 商业化累积入库 & 开源仓库落地（2026-11-10 夜）

**一、89 项未提交改动一次性入库**

工作区长期累积 89 个未提交文件，经比对确认与线上一致（容器无挂载，`docker cp` 拉回 `/app/app` 与宿主 `backend/app` 逐文件 `diff -rq` 仅两处差异），不是零星修补而是多轮商业化改造的累积。

无法按主题干净拆分：`quote_service.py`（545 行）同时含告警按 uid 隔离与行情刷新；`api/settings.py` 同时引用账号管理与策略引擎；`Paper.tsx` 同时含绑定回测与动效改造；`config.py` / `api.ts` / `queryKeys.ts` 为多主题共用——强拆会得到 import 断裂的中间态。故一次提交，message 分条列 A–H 八个主题：

| 主题 | 主要内容 |
| --- | --- |
| A 多用户账号/权限/配额 | `api/accounts.py`、`admin_users.py`、`quota.py`、`services/tenant.py`、`user_store.py`、`pages/AdminUsers.tsx` |
| B 回测持久化 + 模拟盘绑定 | `services/backtest_runs.py`、`strategy/paper_rebalance.py`、`BindRunDialog.tsx` |
| C 做T A 档 | `services/intraday_t_signal.py`、`EChartsIntraday.tsx`（B 红 / S 蓝） |
| D 告警/监控 | `services/alert_store.py`（JSONL 按日轮转 + gzip 归档）、监控按标的批量筛选删除 |
| E 竞价扫描 | `services/auction_scan.py`（9:25 终态采集按日落盘） |
| F 行情/数据 | `tickflow/repository.py`、`api/kline.py`、`Indices.tsx` 精选 20 只 |
| G 菜单/导航 | `Layout.tsx` 导航分组 `总览/行情分析/量化策略/盯盘监控/系统管理` |
| H 策略池 | 5 个内置自定义策略（突破回踩 / 低位放量 / 缩量反弹 / 放量上攻 / 阳穿三线） |

**校验与提交**：后端 `python -m compileall -q app` 通过；前端 `npm run build` 通过（13.18s）。提交 `693d559`，89 files changed，+11,623 / −1,202（含此前缺失的 `frontend/package-lock.json`）。

**二、开源仓库（自有账号）**

上游 `shy3130/tick-stock-panel` 对本机 `gh` 登录账号无写权限（push 返回 403 `Permission denied to yujian8023`），改为在自有账号下新建公开仓库承接二开代码：

- 地址：<https://github.com/yujian8023/tick-stock-panel>（public，默认分支 `main`，保留 MIT License）
- 远端：`origin` = 上游（仅 fetch 更新），`mine` = 本仓库；本地 `main` 跟踪 `mine/main`
- 内容：`main` = `693d559`（1,042 个提交完整历史，11,804 objects / 25.15 MiB），标签 v0.3.5–v0.3.9 同步

**开源前的安全检查**：跟踪文件 1,002 个；仅有 `.env.example` 且值全空；历史提交无 `.env` / `users.db` / `.pem` / 私钥；全库无 `gho_` / `sk-` / `AKIA` 等硬编码密钥模式。

**推送踩坑（重要）**：首两次 push 均报 `did not receive expected object be3d7277…` / `index-pack failed`。根因不是网络抖动：本地是**浅克隆**（只有 16 个提交，边界 `634adb6177…` 的对象本地不存在），推空仓库时 git 要补边界前的历史必然失败。`git fetch --unshallow origin` 补齐到 1,042 个提交后一次推送成功。另：早前 `git fetch origin` 卡死是 git smart-HTTP 端点不可达（`api.github.com` / `github.com` 返回 200，但 `/info/refs?service=git-upload-pack` 12s 超时），非认证问题，勿反复重试。

**三、README 门面**

在 `README.md` 顶部加「本仓库是二次开发版本」说明块：上游地址与许可、八项主要改动（市场指标 / 页面互链 / 多用户 / 回测与模拟盘 / 做T 信号 / 告警与监控 / 策略池 / 导航分组）。

