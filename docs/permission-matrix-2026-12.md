# 高危管理接口权限矩阵自查（P0-1.4）

日期：2026-12-04 · 范围：`backend/app` 全部 `/api/*` 端点 · 方法：容器内 introspection + 实测

## 一、结论

1. **API Token 调不到任何高危写接口。** Token 通道走 `api_gateway.evaluate()`，先认证再查规则表，**未命中规则表一律 403**。229 个写接口里只有 22 个对 Token 开放，且全部落在 `run:backtest` / `paper:trade` / `write:ext` / `*`（票据）四个 scope 内；`admin`、`settings/*`、`api-tokens`、`data-sources`、插件、密钥、`kline/sync` 等管理面接口全部不在规则表中，Token 拿到的是「该端点未对外开放」。
2. **会话侧有两道闸，管理面写接口 103 个全部拦住。** 229 个写接口中，32 个由路由内 `require_admin` 依赖拦截、80 个由 `main.py::_ADMIN_ONLY_WRITE_PREFIXES` 中间件拦截（9 个两者都有），合计 103 个，非管理员访问一律 403。
3. **剩下 126 个写接口没走 admin 闸，但都不是管理面。** 12 个是登录/注册/改密等本就应公开的认证接口（`/api/auth/*`、`/api/accounts/*`），114 个是按用户/租户隔离的业务写（自选、模拟盘、策略、因子、告警、监控规则等），逐个核过隔离实现，见第四节。
4. **自查过程中发现 3 个真实问题，已修复并验证**：端点测速接口的 SSRF、扩展数据配置读取的凭据外泄面、全市场行情手动刷新无节流。详见第五节。

**回答 1.4 的核心问题：Token 现在不能调高危写接口，未来新增接口也默认不能——这是白名单机制，不是靠逐个记得加 `require_admin`。**

## 二、判定链路

```
请求 /api/*
 ├─ OPTIONS → 放行
 ├─ 写方法 + 非 Bearer + 跨站 Origin → 403（CSRF 闸，1.5 已加固）
 ├─ 认证白名单（登录/探活/设密）→ 放行
 ├─ Authorization: Bearer <token>
 │    └─ api_gateway.evaluate()
 │         ├─ Token 无效/吊销 → 401
 │         ├─ required_scope() 返回 None → 403「未对外开放」  ← 默认拒绝
 │         ├─ scope 不匹配 → 403
 │         └─ 限流 → 429
 └─ 会话 Cookie
      ├─ 无会话用户（单用户密码模式）→ 视为面板主人
      ├─ 多用户会话 → request.state.user + tenant 上下文
      │    └─ _needs_admin_write(method, path) 且非 admin → 403
      └─ 路由内 require_admin → 403
```

两条通道互不交叉：Bearer 请求不会进入会话分支，会话请求也不会进 Token 分支。因此「Token + 管理员 Cookie 同时携带」不会提权，实测见第六节。

## 三、高危管理接口矩阵（代表项）

| 接口 | 会话非管理员 | API Token |
|---|---|---|
| `PATCH /api/admin/users/{user_id}` | 拒绝（require_admin） | 拒绝(403) |
| `PUT /api/admin/quota-defaults` | 拒绝（require_admin） | 拒绝(403) |
| `POST /api/settings/api-tokens` | 拒绝（中间件） | 拒绝(403) |
| `DELETE /api/settings/api-tokens/{token_id}` | 拒绝（中间件） | 拒绝(403) |
| `POST /api/settings/tickflow-key` | 拒绝（中间件） | 拒绝(403) |
| `POST /api/settings/plugin-key` | 拒绝（中间件） | 拒绝(403) |
| `POST /api/settings/plugins/{name}/install` | 拒绝（中间件） | 拒绝(403) |
| `POST /api/settings/data-sources` | 拒绝（中间件） | 拒绝(403) |
| `POST /api/settings/data-sources/reload` | 拒绝（require_admin） | 拒绝(403) |
| `POST /api/settings/switch_endpoint` | 拒绝（中间件） | 拒绝(403) |
| `PUT /api/settings/preferences/email-smtp` | 拒绝（中间件） | 拒绝(403) |
| `POST /api/kline/sync` | 拒绝（中间件） | 拒绝(403) |
| `POST /api/regime/recompute` | 拒绝（中间件） | 拒绝(403) |
| `POST /api/analysis-menus/reorder` | 拒绝（中间件） | 拒绝(403) |
| `POST /api/backtest/mining/runs` | 拒绝（中间件） | 拒绝(403) |
| `PATCH /api/backtest/mining/config` | 拒绝（中间件） | 拒绝(403) |
| `POST /api/ext-data` | 拒绝（require_admin） | 拒绝(403) |
| `POST /api/ext-data/{config_id}/pull/run` | 拒绝（中间件） | 拒绝(403) |
| `POST /api/settings/test_endpoint` | **允许**（本次已加 SSRF 校验） | 拒绝(403) |
| `POST /api/intraday/refresh` | **允许**（本次已加 10s 节流） | 拒绝(403) |
| `POST /api/data/refresh-cache` | **允许**（只清/重建内存缓存） | 拒绝(403) |
| `POST /api/strategies/reload` | **允许**（只重载策略注册表） | 拒绝(403) |

## 四、126 个未走 admin 闸的写接口

### 4.1 公开认证类（12 个，设计如此）

`/api/auth/{login,logout,setup,change-password}`、`/api/accounts/{login,logout,register,change-password,forgot-password,reset-password,send-verify,verify-email}`。这些接口本身要能在未登录状态调用；登录后的改密依赖会话身份自证，不接受传入 user_id。`setup` 另有「服务器主人」门禁（1.5 已加固）。

### 4.2 用户域写（114 个，按租户/用户隔离）

| 前缀 | 数量 | 隔离依据 |
|---|---:|---|
| `/api/strategies` | 17 | 策略配置落租户目录，引擎按租户实例化 |
| `/api/watchlist` | 16 | 自选/分组按租户目录 |
| `/api/paper` | 13 | 模拟盘账户按 `tenant.current_user_id()` 分户；Token 走 `paper:trade` |
| `/api/backtest` | 10 | 候选/运行记录按用户；Token 走 `run:backtest` |
| `/api/settings` | 9 | 均为个人偏好（看板布局、导航、列设置、t-signals） |
| `/api/factors` | 8 | `factors/store.py::_dir` 用 `tenant.priv_base()` |
| `/api/auction` | 5 | 策略与偏好按 uid |
| `/api/monitor-rules` | 5 | `strategy/monitor_rules.py` 用 `tenant.priv_base()/monitor_rules` |
| `/api/custom-signals` | 4 | 租户目录 |
| `/api/alerts` | 4 | `alert_store` 按租户 |
| `/api/kline` | 3 | 只读批查（日 K/分钟批、标的名），不落盘 |
| `/api/screener` | 3 | 只读选股运行，结果按用户 |
| `/api/financials` | 3 | AI 报告按租户 |
| `/api/stock-analysis` | 3 | 同上 |
| `/api/market-recap` | 3 | 同上 |
| `/api/lots` | 2 | `strategy/lots.py::_dir` 用租户 |
| `/api/custom` | 2 | 助手会话按租户 |
| `/api/intraday` | 1 | 全局行情刷新，只读拉取，本次加 10s 节流 |
| `/api/data` | 1 | 只清/重建内存缓存，不动数据 |
| `/api/events` | 1 | SSE 票据签发，Token 走 `*` |
| `/api/rps` | 1 | 只读轮动分析 |

这 114 个的共同点：写入目标要么是调用者自己的租户目录，要么根本不落盘（纯计算）。没有发现「任意登录用户可改全局配置/密钥/他人数据」的接口。

## 五、发现与处置

### F1 端点测速接口 SSRF（已修）

`POST /api/settings/test_endpoint` 原先接收任意 `url`，服务端拼接 `/health` 后 GET 1~10 次。任意登录用户（包括免费用户）可借此探测内网、云元数据 `169.254.169.254`、容器网桥 `172.17.0.1`，并通过 `follow_redirects=True` 绕过任何 host 校验。

处置（`backend/app/api/settings.py`）：
- 新增 `assert_safe_endpoint_url()`：仅允许 `http/https`、拒绝 URL 内嵌账号密码；解析 hostname 后，任一 IP 非 `is_global` 即 400（覆盖回环、RFC1918、链路本地、`100.64/10`、IPv6 ULA/`::1`）。
- `_http_ping` 改为 `follow_redirects=False`，避免公网地址 302 到内网。
- 未加 `require_admin`：`/data` 页面对普通用户可达（路由未做 admin 守卫），加 admin 闸会改变既有可用性；用地址校验修复漏洞本身，权限面不变。

### F2 扩展数据配置读取的凭据外泄面（已修）

`GET /api/ext-data` 返回 `ExtConfig.to_dict()`，其中 `pull` 原样带 `headers`、`body`、`auth`、`url`。该接口对任意登录用户开放，且对 Token 开放（`read:ext`）。只要管理员在某条拉取配置里填了 `Authorization: Bearer xxx` 或把 token 放在 URL query，普通用户/Token 就能读到明文。

现状核实：容器里 3 条配置中仅 `ext_hy_em` 有 headers（`User-Agent`、`Referer`）和 query（东财 `po/fields` 等展示参数），暂无真实密钥泄露。但字段级通道是通的，属于「今天没钥匙，门没锁」。

处置（`backend/app/api/ext_data.py`）：
- 新增 `_viewer_is_admin()`：Bearer 请求一律非管理员；无 `request.state.user`（单用户密码模式）视为主人；多用户按 `effective_role`。
- 新增 `_mask_pull_config()`：`headers` 值全部替换为 `***`（保留键名）、`body`/`auth` 置 `***`、`url` 的 query 替换为 `?***`；`schedule_minutes`、`response_path` 等非敏感字段保留。
- `list_configs` 按视角输出。不影响 `test_openapi_contract` 冻结的开放面（只改响应内容，不改可达性），也不需要前端改动——非管理员页面只读 `label/fields`。

### F3 全市场行情手动刷新无节流（已修）

`POST /api/intraday/refresh` 任何登录用户可反复调用，每次都触发一次全市场行情拉取，可打光上游配额。前端当前没有调用点（`api.intradayRefresh` 无引用），加节流无兼容风险。

处置（`backend/app/api/intraday.py`）：进程级 10 秒最小间隔，超限返回 429 并提示重试秒数。

## 六、验证

**单元测试**：`backend/tests/test_permission_hardening.py`，25 例全过（容器内 `pytest`）。

- Token 对 10 个代表管理/写路径 `required_scope(...) is None`；`POST /api/ext-data/{id}/ingest` 仍为 `write:ext`，`GET /api/ext-data` 仍为 `read:ext`，`GET .../api-key` 恒为 None。
- 脱敏：headers 值、body、auth、URL query 全部被遮盖，非敏感字段保留；空字段不被无中生有。
- 视角判定：admin 真、free 假、无会话真、Bearer + admin 假。
- SSRF：8 类内网/保留地址、4 类非法 scheme 全部 400；公网地址放行。
- 节流：连续两次刷新，第二次 429，底层只被调用 1 次。

**线上实测**（容器重启后，临时 Token，验证完立即吊销）：

| 请求 | 结果 |
|---|---|
| `GET /api/ext-data`（Token，read:ext） | 200，`ext_hy_em` 的 headers 显示 `{"User-Agent":"***","Referer":"***"}`，url 显示 `.../clist/get?***` |
| `GET /api/admin/users`（同 Token） | 403 |
| `POST /api/ext-data/ext_hy_em/ingest`（同 Token，无 write:ext） | 403 |

**回归**：重启后首页 200；本次只动后端三个文件，前端无需构建。

## 七、剩余风险（已接受，未改）

1. **Token 仍可读扩展数据的配置结构**（`read:ext`）：键名、调度、来源域名可见，值已脱敏。收紧需改 `test_openapi_contract` 冻结的开放面，属对外承诺变更，留待产品决策。
2. **写操作无审计日志**：谁在什么时候改了数据源/密钥/Token 没有落库，只有访问日志。建议后续在 `require_admin` 内统一记一条 `admin_action` 审计。
3. **用户域写无速率限制**：`POST /api/backtest/run`、`/api/screener/run_all` 可被单用户高频触发吃 CPU（Token 通道有限流，会话通道没有）。属资源公平性问题，不是越权。
4. **策略/因子代码执行面**：`/api/strategies/code/save`、`/api/factors/trial` 接受用户代码/表达式，沙箱边界依赖执行引擎（本轮未审）。与权限矩阵正交，单独跟进更好。
5. **`GET /api/settings/data-sources` 回显 `config_dir` 绝对路径**：仅登录用户可见，信息量低，暂不动。

## 八、复现方式

```bash
# 容器内枚举 + 三列判定（route × require_admin/中间件 × token scope）
docker exec -i -w /app tsp /app/.venv/bin/python - <<'EOF'
from app.main import app, _needs_admin_write
from app.services.api_gateway import required_scope
...  # 见本文件第二节口径
EOF

# 测试
docker cp backend/tests/test_permission_hardening.py tsp:/app/tests/
docker exec -w /app tsp /app/.venv/bin/python -m pytest tests/test_permission_hardening.py -q
```
