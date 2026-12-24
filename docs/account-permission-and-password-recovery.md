# 账号权限收口 与 找回密码修复（2026-11-19）

关联提交：

- `889456d7` feat(权限): 账号权限收口 — A股数据录入/配置仅管理员, 其他用户只保留使用权
- `95d71590` fix(账号): 忘记密码不再要求邮箱已验证

---

## 1. 背景

普通账号（如 `evilson8023@163.com`，role=free）登录后仍能看到并操作属于管理员的功能：

- 设置页 9 个 Tab 全部可见，可直接切换「能力路由」、增删数据源、改 AI 密钥、改 SMTP/Webhook、建开放接口 token；
- 侧栏提示「实时行情不可用 · 去配置数据源」，把管理员的运维动作推给普通用户；
- 实时监控页可改全局行情轮询间隔、全量分钟落盘、连板降级修正、推送通道。

产品规则：**A股相关数据的修改与录入只有管理员可做，相关管理页面不对普通用户开放，其他用户只有使用权。**

同时发现另一条独立故障：管理员账号 `email_verified=0`，而 `forgot-password` 只对已验证邮箱发码，导致「退出后无法自助找回密码」的死锁。

---

## 2. 权限模型

| 维度 | 管理员 | 普通用户 |
|---|---|---|
| 数据源 / 能力路由 / AI 密钥 / TickFlow Key / 开放接口 token | 可读写 | 只读（设置页不展示） |
| K线同步、指数/财务同步、盘后管道、数据清理 | 可执行 | 403 |
| 市场环境重算、周期重扫、因子挖掘与发布 | 可执行 | 403（页面仍可读缓存结果） |
| 全局行情轮询 / 实时行情开关 / 全量分钟 / 连板降级 / 推送通道(SMTP、Webhook) | 可配置 | 界面隐藏 + 写接口 403 |
| 个人看盘偏好（导航、看板布局、自选列、t-signals、页面刷新、分时图刷新） | 可改 | 可改 |
| 选股扫描（跑一遍命中数）、行情手动刷新、周期定位读、市场环境读 | 可执行 | 可执行 |

判定原则：**写入「全局数据/全局配置」= 管理员；「读」与「个人偏好」= 所有用户。**

---

## 3. 后端实现（`backend/app/main.py`）

在 `auth_middleware` 的 `user_token` 分支内、`tenant.set_current_user` 之后集中校验：

```python
_ADMIN_ONLY_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

def _needs_admin_write(method: str, path: str) -> bool:
    if method not in _ADMIN_ONLY_METHODS or path in _ADMIN_ONLY_WRITE_EXEMPT:
        return False
    return any(path.startswith(p) for p in _ADMIN_ONLY_WRITE_PREFIXES)
```

命中时返回：

```http
403
{"detail": "该功能仅管理员可操作, 数据由管理员统一维护", "code": "ADMIN_ONLY"}
```

### 3.1 受保护前缀（`_ADMIN_ONLY_WRITE_PREFIXES`）

```
/api/settings/preferences/      # 全局 preferences（超时/压缩/管道/复盘推送等）
/api/settings/data-sources      # 数据源增删改与测试
/api/settings/plugins/          # 插件管理
/api/settings/plugin-key
/api/settings/ai                # AI 提供方与密钥
/api/settings/tickflow-key
/api/settings/api-tokens        # 开放接口 token
/api/settings/switch_endpoint
/api/settings/onboarding/complete
/api/analysis-menus             # 分析菜单为全局结构
/api/regime/                    # 市场环境/主线重算
/api/cycle/                     # 周期重扫（POST /scan/run）
/api/kline/sync                 # K线同步写入
/api/capabilities/              # 能力路由重探测
/api/backtest/mining            # 因子挖掘与发布
/api/ext-data/                  # 扩展数据源写入
```

### 3.2 个人偏好白名单（`_ADMIN_ONLY_WRITE_EXEMPT`）

```
/api/settings/preferences/t-signals
/api/settings/preferences/nav-order
/api/settings/preferences/nav-hidden
/api/settings/preferences/dashboard-layout
/api/settings/preferences/watchlist-columns
/api/settings/preferences/screener-result-columns
/api/settings/preferences/watchlist-groups-in-nav
/api/settings/preferences/realtime-monitor   # 页面实时刷新 / 分时图刷新 / 策略监控
```

### 3.3 两个容易误伤的端点（已放行，勿再纳入）

| 端点 | 原因 |
|---|---|
| `POST /api/screener/run_all` | 选股页进入即自动调用，用于计算各策略命中数，属"使用"而非"录入"；锁死会让普通用户选股页直接报错 |
| `POST /api/intraday/refresh` | 分时图手动刷新（自选/策略），属看盘使用功能 |

`GET /api/cycle/scan`、`GET /api/regime/latest` 等只读接口不受影响（闸只拦写方法）。

---

## 4. 前端实现

| 文件 | 改动 |
|---|---|
| `pages/Settings.tsx` | `TabDef` 增 `adminOnly`；`data-sources / ai / ext-pages / timeout / menus / api-tokens / system` 标记为管理员专属；组件内按 `['account-me']` 结果过滤 `visibleTabs`，非管理员只剩「实时监控」「做T设置」；直链 `?tab=data-sources` 自动回落 |
| `pages/settings/Monitoring.tsx` | 新增 `isAdmin`；「行情轮询」「全量分钟」「连板梯队降级修正」「推送通知」四张全局卡用 `{isAdmin && (...)}` 包裹 |
| `components/Layout.tsx` | 侧栏实时行情开关、状态行、设置齿轮与折叠态指示点仅管理员渲染；普通用户不再看到该设置块（2026-12-25 补齐）。非管理员在实时模式可用时仍保留四只核心指数行情条 |
| `components/Layout.tsx` | 侧栏底部「设置」旁的版本号（`v0.3.3`）、发现新版本的下载图标、`railMode` 折叠态右上更新小圆点，统一加 `me?.role === 'admin'` 条件——普通用户不再显示任何版本号与下载/更新入口；`pages/settings/System.tsx` 内的版本与更新区块本身位于 adminOnly 的「系统设置」Tab，无需重复处理 |
| `pages/AbnormalMoves.tsx` | 「竞价数据源未配置」空态：管理员保留配置入口，普通用户只提示「由管理员统一配置」 |
| `pages/Regime.tsx` | 「重算」按钮仅管理员可见；三处空态文案按角色分流（普通用户提示联系管理员） |

前端取角色统一写法：

```ts
const meQuery = useQuery({
  queryKey: ['account-me'],
  queryFn: () => api.accountMe().then(r => r.user),
  retry: false,
  staleTime: 60_000,
})
const isAdmin = meQuery.data?.role === 'admin'
```

---

## 5. 实测记录

测试账号：`evilson8023@163.com`（role=free，会话 jar `/tmp/evil.jar`）。

### 5.1 普通用户 — 应拦截（403）

```
PUT  /api/settings/preferences/data-providers     403
PUT  /api/settings/preferences/email-smtp         403
PUT  /api/settings/preferences/realtime-quotes    403   # 全局实时行情开关
PUT  /api/settings/preferences/quote-interval     403   # 全局轮询间隔
POST /api/settings/data-sources/test              403
POST /api/settings/ai                             403
POST /api/settings/api-tokens                     403
POST /api/regime/recompute                        403
POST /api/cycle/scan/run                          403
POST /api/screener/run_all                        200 ✅（放行，选股使用）
POST /api/intraday/refresh                        200 ✅（放行，行情刷新）
POST /api/kline/sync                              403
POST /api/backtest/mining/run                     403
POST /api/analysis-menus/reorder                  403
```

### 5.2 普通用户 — 应可用（200）

```
PUT  /api/settings/preferences/t-signals          200
PUT  /api/settings/preferences/realtime-monitor   200
GET  /api/settings/preferences                    200
GET  /api/cycle/scan?limit=5                      200
GET  /api/regime/latest                           200
```

### 5.3 管理员侧放行验证

临时将 `evilson`(id=29) 提升为 admin 实测：`PUT /api/settings/preferences/data-providers` 返回 **200**，`/api/accounts/me` 显示 `is_admin=true`；验证后立即回滚为 `free`，复查同一接口恢复 403。

### 5.4 界面验收

- 管理员（`462806137@qq.com`）：设置页 9 个 Tab 齐全；实时监控页 4 张全局卡全部可见；「邮件 SMTP」显示已配置；数据源页能力路由 7 项可编辑；`/data` 正常进入；侧栏实时行情 fuyao 运行中。
- 普通用户：设置页仅 2 个 Tab；直链 `?tab=data-sources` 落到「实时监控」；推送通知卡不出现；侧栏提示「实时行情由管理员统一开通」；`/data` 提示无管理员权限。
- 版本号：管理员侧栏「设置」右侧显示 `v0.3.3` 与更新下载图标（实测截图可见）；普通用户该位置为空——渲染条件为 `me?.role === 'admin'`，而免费账号 `/api/accounts/me` 实测返回 `role=free`，故不渲染。其余带 `Download` 图标的按钮（策略库、分时图、分钟同步等）均为数据下载语义，与版本更新无关，保持不受角色影响。

---

## 6. 找回密码修复（`95d71590`）

### 6.1 根因

```python
# 修复前
if user is not None and user_store.is_email_verified(user):
    发送重置验证码
return {"ok": True, "dev_code": dev_code}   # 不发也返回 ok
```

`462806137@qq.com` 的 `email_verified=0` → 接口返回 `{"ok":true}` 但根本没发信，前端还显示「验证码已发送」。

### 6.2 修复

只要账号存在即向**注册邮箱本身**发码。验证码只送达邮箱本人，能拿到码即证明邮箱归属，不存在越权；响应层仍统一返回 `ok` 保持防枚举（无法用于探测邮箱是否注册）。

前端提示由「若该邮箱已注册并已验证…」改为「若该邮箱已注册，重置验证码已发送…」。

### 6.3 实测

```
POST /api/accounts/forgot-password {"email":"462806137@qq.com"}
→ {"ok":true,"dev_code":null}      # dev_code=null 表示 SMTP 真发信
```

数据库落地：`user_id=1 · purpose=reset_password · 6位 · 未使用`（修复前不会产生该记录）。
用户随后完成重置，管理员账号恢复登录，会话正常。

---

## 7. 发版步骤（本机 Docker 单容器）

```bash
cd tsp-src/frontend && npm run build           # 无 pnpm，用 npm
docker cp ../backend/app/main.py       tsp:/app/app/main.py
docker cp ../backend/app/api/accounts.py tsp:/app/app/api/accounts.py
docker cp dist/.                       tsp:/app/static/
docker exec tsp sh -c "kill 1"                  # 重启，约 20~26s 后 /health 恢复 200
```

---

## 8. 遗留与后续

1. **全局 preferences 的单文件问题**：个人类偏好（导航顺序、看板布局、t-signals、realtime-monitor 等）仍写在全局 `preferences.json`，多用户会互相覆盖。当前只做权限放开，未做存储层按用户拆分（P2）。
2. **`analysis-shared.tsx` 的「配置数据源」弹窗**：用于分析页字段映射选择，不是数据源管理，暂未收口；若判定属于管理动作可再关闭。
3. **管理员邮箱仍未验证**（`email_verified=0`）：因 6.2 已取消该门槛，不再阻塞找回密码；如需消除「未验证」角标，登录后在个人菜单重发验证码完成验证即可。
4. **权限改动未覆盖的写入点**：后续新增全局写接口时，需同步加入 `_ADMIN_ONLY_WRITE_PREFIXES`，否则默认对所有登录用户开放。

---

## 9. 普通用户页面的误报 403（2026-12-02）

收口后出现过两处「普通用户一打开页面就弹权限错误」，都不是越权拦截本身有问题，而是前端替用户发了管理员专属请求。

### 9.1 财务分析页：能力矩阵 403

现象：普通用户打开 `/financials` 立即弹「无管理员权限」。

根因：页面用矩阵判断财务能力可用性，调用 `useCapabilityMatrix()` 时默认 `enabled=true`；
`GET /api/settings/capability-matrix` 是 `require_admin`（矩阵暴露数据源与路由细节），
普通用户 → 403 `无管理员权限` → 全局错误 toast。

修复：改用共享的 `useIsAdmin()`（`account-me` 缓存），以 `useCapabilityMatrix(isAdmin === true)` 门控；
非管理员不请求矩阵，能力门控回退到 `useCapabilities` + `GET /api/financials/status`（这两个接口对所有登录用户开放）。

实测（free 账号）：页面正常渲染 5 张表卡片与搜索框，无 toast，右上「全部同步」不显示（同步按钮本就仅管理员）。

### 9.2 个股分时：补齐写入触发全局写闸

现象：普通用户点「分时」/ 打开个股弹窗，提示「该功能仅管理员可操作, 数据由管理员统一维护」。

根因：分时读取 `GET /api/kline/minute` 对所有人开放，但分钟数据**补齐**走 `POST /api/kline/sync_minute_single`，
命中 `main.py` 的 `_ADMIN_ONLY_WRITE_PREFIXES`（`/api/kline/sync`）。`StockMultiDayIntradayChart`
在本地分区不足时自动触发补齐，`StockIntradayChart` 空态还有「是否立即获取」按钮，普通用户必踩。

修复：两个组件用 `useIsAdmin()` 门控 —— 非管理员不自动补齐、不渲染获取/重试按钮，空态改静态提示
「分钟数据由管理员统一维护，当前仅展示已落库部分」。管理员行为不变。

实测（free 账号，600737.SH）：分时正常渲染已落库的 12-02 数据、做T适配徽标与策略回测，无 403、无权限提示；
后端日志无新增 `sync_minute_single` 403。

### 9.3 结论与约束

- 页面渲染路径上**不得**替普通用户发管理员专属请求（矩阵、同步、偏好写）；按钮级权限用 `useIsAdmin()` 收口。
- 普通用户对 A 股数据的定位保持「只看已落库」：读取开放，写入归管理员。


---

## 10. 侧栏实时行情开关收口（2026-12-25）

### 10.1 问题

`components/Layout.tsx` 的侧栏仍向普通用户渲染「实时行情」整块：状态行、齿轮和开关都在，
只是点开关会 403，普通用户还能看到「由管理员统一开通」的文案。权限表里写的「界面隐藏」
并没有覆盖这个入口。

### 10.2 实现

- `isAdmin` 沿用 `account-me` 的 `role === 'admin'`；
- 展开态：`实时行情` 状态行、数据源名称、轮询状态、设置齿轮、开关、暂停/自选提示统一包在
  `{isAdmin && (...)}` 内；
- 折叠态：右侧只显示状态点的按钮也只在 `isAdmin` 时渲染；
- 非管理员不再渲染「实时行情由管理员统一开通」文案，避免把管理员动作暴露成用户待办；
- 指数行情条不受影响：`SidebarIndexQuotes` 仍按原条件渲染，实时模式可用时普通用户照常看到
  上证/深成/创业板/科创综指四只指数；实时模式不可用时该条原本就不显示。

### 10.3 验收

- 构建：`npm run build` 通过；入口 `index-D__DYM8_.js`；
- 部署：`docker cp frontend/dist/. tsp:/app/static/`；
- 页面：`https://beta.lazhuzai.com/market-indicators?v=20261225-realtime1`；
- 普通账号（`p0test@lazhuzai.com`，免费版）实测：展开态侧栏没有「实时行情」行、齿轮和开关，
  折叠态也没有状态点；导航、设置、用户块正常；
- 管理员分支保留 `{isAdmin && ...}` 原渲染，未用管理员账号单独截图验收。
