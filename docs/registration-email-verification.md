# 注册流程：下线「跳过验证」，强制执行邮箱验证（2026-11-21）

关联提交：见本轮 `git log`（`fix(accounts): 注册必须完成邮箱验证，移除跳过入口`）。

---

## 1. 背景与规则

改造前：注册成功后后端**立即** `create_session` + 写 cookie，前端进入「验证邮箱」页但底部有
「跳过，直接进入（稍后验证）」，点一下即进入面板。即使删掉按钮，用户「关闭页面 → 重新登录」也能进入，
因为 `login` 不校验 `email_verified`。

新规则：

1. 注册成功后**不发放会话**，只发验证码，必须完成邮箱验证才建立登录态；
2. 登录时若 `email_verified=false`，返回 **403 `EMAIL_UNVERIFIED`**，不发会话，前端转「验证邮箱」并自动重发码；
3. 未登录状态下也能凭 `email` 重发验证码、提交验证码（验证成功后补发会话）——否则刚注册、无会话的用户无法继续；
4. **不追溯存量会话**：已经建立的有效会话（如管理员当前登录态）继续可用，只对「新注册」和「重新登录」强制。

---

## 2. 后端改动（`backend/app/api/accounts.py`）

| 端点 | 改造前 | 改造后 |
|---|---|---|
| `POST /register` | 201 `{user}` + set-cookie | 201 `{user, need_verify:true, sent, dev_code}`，**不写 cookie**，创建用户后直接发码 |
| `POST /login` | 200 `{user}` + set-cookie | 密码正确但未验证 → 403 `{"detail":"EMAIL_UNVERIFIED"}`，不发会话 |
| `POST /send-verify` | 需登录，`SendVerifyRequest` 空 body | 登录 → 发当前用户；未登录 → 按 body.email 查号发码；无此账号或已验证统一 `{ok:true,sent:false}` |
| `POST /verify-email` | 需登录 | 登录 → 验证当前用户；未登录 → 凭 `code+email` 定位账号，成功后 `create_session` + 写 cookie |

请求模型新增可选字段：

```python
class SendVerifyRequest(BaseModel):
    email: str | None = None   # 未登录重发时使用

class VerifyEmailRequest(BaseModel):
    code: str
    email: str | None = None   # 未登录验证时用于定位账号
```

防枚举：未登录 `verify-email` 找不到账号时与「验证码错误」返回同一 400 文案
「验证码不正确或已过期」；`send-verify` 对不存在/已验证账号统一返回 `sent:false`。

---

## 3. 前端改动

| 文件 | 改动 |
|---|---|
| `lib/api.ts` | `accountRegister` 返回类型扩为 `{user, need_verify, sent, dev_code?}`；`accountSendVerify(email?)`、`accountVerifyEmail(code, email?)` 支持匿名传参 |
| `pages/Auth.tsx` | 注册成功分支不再二次调用 `send-verify`（改消费注册响应里的 `sent/dev_code`，避免 60 秒限流）；verify 提交带 `email`；登录 `onError` 识别 `EMAIL_UNVERIFIED` → 转 verify 并自动重发；**删除底部「跳过，直接进入（稍后验证）」**；verify 态底部改为「没收到？重新发送验证码」+「返回登录」 |
| `pages/Auth.tsx` | 文案：注册按钮 `注册并发送验证码`；注册副标题「创建账号，验证邮箱后即可使用」；verify 副标题去掉「（可跳过）」 |
| `pages/Auth.tsx` | 新增 `resending` 状态与 `resendCode()`：成功/限流/开发模式 `dev_code` 三种提示分流 |

---

## 4. 实测记录（本机容器 `tsp`，`http://localhost:3018`）

测试账号 `verifytest1795272444@example.com`（id=32），密码 `Test123456`。

```
# 1) 注册：201，无 Set-Cookie，返回 need_verify
POST /api/accounts/register
→ 201 {"user":{...,"email_verified":false},"need_verify":true,"sent":true,"dev_code":null}
→ cookie jar 中 session 条数 = 0 ✅

# 2) 未验证邮箱登录：403 且不发会话
POST /api/accounts/login
→ 403 {"detail":"EMAIL_UNVERIFIED"} ✅

# 3) 未登录重发验证码
POST /api/accounts/send-verify {"email":"nobody_xyz@example.com"} → {"ok":true,"sent":false}   # 防枚举
POST /api/accounts/send-verify {"email":"<未验证账号>"}          → 429 发送过于频繁（60s 限流，符合预期）

# 4) 未登录提交验证码：200 + 补发会话
POST /api/accounts/verify-email {"email":"...","code":"743630"}
→ 200 {"ok":true} + set-cookie: tf_user_session=...
GET /api/accounts/me（带该 cookie）→ email_verified=true ✅

# 5) 已验证后重新登录：200 + 会话
POST /api/accounts/login → 200 {"user":{...}} ✅
```

前端产物检查：`dist/assets/Auth-*.js` 中已无「稍后验证」文案，存在「注册并发送验证码」。

---

## 5. 存量账号影响（需知悉）

- 管理员 `462806137@qq.com`（id=1）`email_verified=false`：**当前会话不受影响**，但会话过期后重新登录会被要求验证邮箱。
  现 SMTP 已配置（实测 `sent:true`），验证码可正常收信；也可在个人菜单完成验证消除「未验证」角标。
- 任何历史未验证账号同理，属于本次改造的预期后果。

---

## 6. 发版步骤

```bash
cd tsp-src/frontend && npm run build
docker cp ../backend/app/api/accounts.py tsp:/app/app/api/accounts.py
docker cp dist/.                          tsp:/app/static/
docker exec tsp sh -c "kill 1"            # 约 20~30s 后 /health 恢复 200
curl -s http://localhost:3018/health
```
