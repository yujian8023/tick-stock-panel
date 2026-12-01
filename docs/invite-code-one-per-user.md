# 邀请码：一码一人 + 管理员后台菜单

内测期注册闸门从「共享码」升级为「一码一人」：管理员在后台生成邀请码，发给谁就谁用，注册成功后该码立即失效。

## 目标

- 前期不公开对外注册，只认码。
- 一码一人：用完即失效，杜绝一个码在小圈子里扩散。
- 管理员可自助生成、查看、停用，不用再改服务器文件。
- 兼容早期已发出去的共享码，支持一键停用。

## 数据模型

`user_data/users.db` 新增两张表（`user_store._init_schema` 自动创建）：

| 表 | 字段 | 说明 |
|---|---|---|
| `invite_codes` | `id` / `code` / `note` / `max_uses` / `used_count` / `disabled` / `created_at` / `created_by` | `code` 唯一；`max_uses=1` 即一码一人，`0` 为不限次 |
| `invite_uses` | `id` / `code_id` / `email` / `used_at` | 记录谁在何时用了哪个码 |

码格式 `LZZ-XXXX-XXXX`，字符集去掉易混的 `O/0/I/1`。

## 注册流程

`backend/app/api/accounts.py::register`：

1. 库里没有任何用户（全新部署）→ 免码，避免初始化锁死。
2. 否则必须带码：调 `user_store.redeem_invite_code(code, email)`。
3. 消费是原子的：`UPDATE invite_codes SET used_count = used_count + 1 WHERE id=? AND disabled=0 AND (max_uses=0 OR used_count < max_uses)`，`rowcount != 1` 即视为不可用。并发下不会一码两用。
4. 库码失败时回落到旧共享母码（环境变量 `REGISTER_INVITE_CODE` 或 `data/register_invite_code.txt`）。
5. 建号失败（邮箱已存在等）→ `release_invite_code` 回滚占用，不白耗码。

## 管理员接口

`backend/app/api/admin_users.py`，全部要求 `admin` 角色：

- `GET /api/admin/invite-codes`：列表（可用 → 已用完 → 已停用排序）+ 统计 + 旧共享母码。
- `POST /api/admin/invite-codes`：批量生成，参数 `count`(1–200) / `note` / `max_uses`。
- `PATCH /api/admin/invite-codes/{id}`：`disabled` 停用或恢复。
- `DELETE /api/admin/invite-codes/legacy`：删除共享母码文件；若码来自环境变量则返回 `env_configured=true` 提示需重启。

## 前端

注册表单在提交前做本地校验，避免空码/错码直接打到后端：

- 邀请码必填（库内无用户的首个账号除外，与后端免码规则一致）；
- 去空白后长度 6–32、仅允许字母/数字/连字符，形如 `LZZ-XXXX-XXXX`（区分大小写）；
- 空码或格式不符时提交按钮禁用，并在输入框下给出提示；`handleSubmit` 再做一层兜底拦截。

- `frontend/src/lib/api.ts`：新增 `adminListInviteCodes` / `adminCreateInviteCodes` / `adminUpdateInviteCode` / `adminDisableLegacyInviteCode` 与 `InviteCodeRow` / `InviteCodeStats` 类型。
- `frontend/src/pages/AdminUsers.tsx`：新增「邀请码」tab，包含统计卡、生成表单（数量 / 备注 / 一码一人或不限次）、生成结果一键复制、共享母码告警条、列表（状态 / 使用账号 / 停用恢复 / 复制）。

## 验证记录

存储层（临时 DATA_DIR）：

- 生成 3 码 → 统计 `total=3 available=3`。
- 同一码第二次兑换返回 `None`（一码一人生效）。
- 停用后兑换失败，恢复后成功。
- `release` 后码重新可用。
- 无效码 `LZZ-XXXX-XXXX` 拒绝。

接口层（容器内 TestClient，临时 DATA_DIR）：

- 无码注册 `403 请填写邀请码`；假码 `403 邀请码无效、已被使用或已停用`。
- 正确码 `201`；同码注册第二个账号 `403`。
- 邮箱重复 `409`，且该码回滚为 `available`。
- 管理员 `GET/POST/PATCH/DELETE legacy` 全部 200/201；普通用户访问 `403`。

线上（`127.0.0.1:3018`，正式 `users.db`，15 个既有用户）：

- `GET /api/admin/invite-codes` 未登录 `401`。
- 无码 / 假码注册均 `403`，未写入库。
- 邀请码表已创建，初始 `total=0`。
- 公网 `https://beta.lazhuzai.com` 首页 `200`。

## 已知限制

- 码没有过期时间（用户未要求）；需要时可后续加 `expires_at`。
- 已用完的码不能恢复（避免一码二用）。
- 共享母码若来自环境变量，后台删除文件不生效，需改部署环境并重启。
- 邀请码 tab 的实际界面渲染需用管理员账号登录确认（本次自动化只覆盖接口与类型检查）。
