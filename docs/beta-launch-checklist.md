# 内测版上线手册（beta.lazhuzai.com）

> 面向：蜡烛仔内测（熟人小范围，功能全开）
> 部署形态：本机 Docker 容器 + Cloudflare Tunnel 穿透，无公网 IP、无备案。

## 1. 访问入口

| 项目 | 值 |
| --- | --- |
| 站点地址 | https://beta.lazhuzai.com |
| 本机服务 | http://localhost:3018（容器 `tsp`） |
| 穿透通道 | cloudflared tunnel `tsp-web`（launchd 服务 `com.cloudflare.tsp-web`） |
| DNS | Cloudflare zone `lazhuzai.com`，CNAME `beta` → `<tunnel-uuid>.cfargotunnel.com`，代理开启 |
| 配置 | `~/.cloudflared/config.yml`（ingress：beta.lazhuzai.com → localhost:3018） |

链路：浏览器 → Cloudflare 边缘（TLS + 缓存） → 隧道 → localhost:3018 → 容器 3018。

## 2. 注册闸门（邀请码）

内测期关闭公开注册，只允许持码用户注册。

- 邀请码存放：`tsp-data/register_invite_code.txt`（容器内 `/app/data/register_invite_code.txt`），**每次请求实时读取，改完立即生效，无需重启**。
- 优先级：环境变量 `REGISTER_INVITE_CODE` > 上述文件；两者都为空 = 恢复开放注册。
- 校验逻辑：`backend/app/api/accounts.py::register`，缺失/错误返回 `403 邀请码不正确或缺失`。
- 前端：`frontend/src/pages/Auth.tsx` 注册表单新增「内测邀请码」输入框；`frontend/src/lib/api.ts::accountRegister(email, password, inviteCode)`。
- 发码：把文件内容原样发给熟人，注册时填入即可。

改码 / 换码：

```bash
cd /Users/yujian/aicoding/aistock
printf 'LZZ-BETA-新码\n' > tsp-data/register_invite_code.txt
```

临时开放注册（例如做公开演示）：

```bash
: > tsp-data/register_invite_code.txt
```

## 3. 会话与安全

- 会话 Cookie：`HttpOnly + SameSite=Lax + Path=/`；`Secure` 按 `X-Forwarded-Proto` 自动判定——经 Cloudflare 走 HTTPS 时自动加 Secure（`backend/app/api/accounts.py::_is_https`、`backend/app/api/auth.py::login`），本地 `http://localhost` 直连仍可用。
- 登录限流：同 IP 连续失败 5 次锁 5 分钟。
- 注册必须完成邮箱验证才发放会话；SMTP 已在管理后台配置（QQ 邮箱 465/SSL）。

## 4. 备份

- 脚本：`tsp-src/scripts/backup_state.sh`
- 定时：launchd `com.lazhuzai.backup`，每日 03:30（睡眠错过会在唤醒后补跑）
- 内容：`tsp-data/user_data`（用户库、偏好、模拟盘、提醒、AI 报告）、`job_store`、邀请码文件、`capabilities.json`；**不含**可重建的行情缓存（约 3 GB）
- 产物：`backups/state/state-YYYYMMDD-HHMMSS.tar.gz`（约 1.5 MB），保留最近 14 份
- 日志：`backups/backup.log`

恢复：

```bash
cd /Users/yujian/aicoding/aistock
tar -xzf backups/state/state-最新.tar.gz -C tsp-data
docker exec tsp sh -c "kill 1"   # 约 55 秒后恢复
```

## 5. 部署流程（改动后）

```bash
# 后端
docker cp backend/app/api/xxx.py tsp:/app/app/api/xxx.py
docker exec tsp sh -c "kill 1"      # 约 55s 重启
# 前端
cd frontend && npm run build
docker cp dist/index.html tsp:/app/static/index.html
docker cp dist/assets tsp:/app/static/
```

健康检查：`curl -s -o /dev/null -w "%{http_code}" http://localhost:3018/api/accounts/status` 返回 200。

## 6. 已知限制（内测期接受）

1. **宿主机端口仍绑定 `0.0.0.0:3018`**：容器由 `docker run` 手工创建（非 compose 管理），改绑定需重建容器并完整复刻启动参数，风险高于收益；公网入口只有 Cloudflare Tunnel，局域网暴露可接受。公测前应改为 `127.0.0.1`。
2. **本机休眠即断服**：合上盖子或睡眠时隧道与容器均不可用；内测期约定"在线时间"，长期需迁移到常开主机。
3. **单点无冗余**：后端进程崩溃由容器 `restart: unless-stopped` 拉起，但无多副本、无外部可用性探测。
4. **数据源依赖第三方**：行情/资金流断供时，做T 与实时信号会延迟或缺失，页面暂只有空态提示，未做显式降级横幅。
5. 无统一免责声明入口：内测为熟人，口头约定"仅供研究、不构成投资建议；模拟盘资金为虚拟"。

## 7. 后续待办

- [ ] 端口收敛到 127.0.0.1 + 重建容器启动脚本（固化参数）
- [ ] 可用性探测（外部 uptime 监控 + 异常通知到邮箱/微信）
- [ ] 做T 信号与实时数据的「数据源断供」显式提示
- [ ] 模拟盘虚拟资金标识常驻
- [ ] 统一免责声明页脚 / 首次登录弹窗
- [ ] 迁移常开主机（云服务器或家用 NAS），脱离笔记本
