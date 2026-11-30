# 内测版上线手册（beta.lazhuzai.com）

> 面向：蜡烛仔内测（熟人小范围，功能全开）
> 部署形态：本机 Docker 容器 + Cloudflare Tunnel 穿透，无公网 IP、无备案。

## 1. 访问入口

| 项目 | 值 |
| --- | --- |
| 站点地址 | https://beta.lazhuzai.com |
| 本机服务 | http://127.0.0.1:3018（容器 `tsp`，仅绑回环） |
| 穿透通道 | cloudflared tunnel `tsp-web`（launchd 服务 `com.cloudflare.tsp-web`） |
| DNS | Cloudflare zone `lazhuzai.com`，CNAME `beta` → `<tunnel-uuid>.cfargotunnel.com`，代理开启 |
| 配置 | `~/.cloudflared/config.yml`（ingress：beta.lazhuzai.com → localhost:3018） |

链路：浏览器 → Cloudflare 边缘（TLS） → 隧道 → 127.0.0.1:3018 → 容器 3018。
宿主机端口只绑回环，局域网内其他设备直接访问 `192.168.x.x:3018` 会被拒绝（已验证）。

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

## 4.5 可用性探测

- 脚本：`tsp-src/scripts/watch_health.sh`，launchd `com.lazhuzai.health`，每 10 分钟一次
- 同时探测公网 `https://beta.lazhuzai.com/api/accounts/status` 与本机 `127.0.0.1:3018`，结果写 `backups/health.log`
- 连续 3 次失败弹 macOS 通知（只打断 momentary 抖动，不刷屏）；恢复时记一条 `RECOVERED`
- 局限：电脑睡眠时脚本不运行，覆盖不到"整机离线"；要覆盖这种情况需外部 uptime 服务（见待办）

## 5. 部署与容器管理

容器由脚本启动，不再手敲 `docker run`：

```bash
cd /Users/yujian/aicoding/aistock/tsp-src
./scripts/run_container.sh           # 首次/启动（绑定 127.0.0.1:3018，自带健康检查）
./scripts/run_container.sh --force   # 删除并重建同名容器
```

日常发版：

```bash
./scripts/local_deploy.sh            # 构建前端 + 同步后端改动文件 + 重启 + 健康检查
./scripts/local_deploy.sh --commit   # 同上，并把容器固化成镜像（dev 与日期 tag）
./scripts/local_deploy.sh --fe-only  # 只发前端（静态覆盖即时生效，不重启）
./scripts/local_deploy.sh --be-only  # 只发后端（跳过前端构建）
```

**改动必须固化**：`docker cp` 只改运行中的容器，容器一旦重建就丢。稳定后执行 `--commit`，或在确认无误时手动：

```bash
docker commit tsp tsp-secondary:dev
docker tag tsp-secondary:dev tsp-secondary:dev-$(date +%Y%m%d)
```

回滚：`docker rm -f tsp && ls docker images` 选旧 tag，然后

```bash
NAME=tsp IMAGE=tsp-secondary:dev-20261130 ./scripts/run_container.sh
```

健康检查：`curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:3018/api/accounts/status` 返回 200。

## 6. 已知限制（内测期接受）

1. **本机休眠即断服**：合上盖子或睡眠时隧道与容器均不可用；内测期约定"在线时间"，长期需迁移到常开主机。
2. **单点无冗余**：后端进程崩溃由容器 `restart: unless-stopped` 拉起，但无多副本、无外部可用性探测，挂掉时不会有任何通知。
3. **数据源依赖第三方**：行情/资金流断供时，做T 与实时信号会延迟或缺失，页面暂只有空态提示，未做显式降级横幅。
4. 无统一免责声明入口：内测为熟人，口头约定"仅供研究、不构成投资建议；模拟盘资金为虚拟"。
5. 容器端口回归环后，局域网其他设备无法直连 3018（如需用手机同网调试，临时 `BIND=0.0.0.0` 重启一次即可，用完改回）。

## 8. 内测期提示与标识

### 8.1 做T / 实时数据断供提示

后端 `GET /api/intraday/t-signals` 新增 `data_status`：

| 字段 | 含义 |
| --- | --- |
| `minute_bars` | 本次计算用到的分钟K条数，0 = 无法出信号 |
| `last_bar_at` / `last_bar_time` | 最后一根分钟K的时间 |
| `live_fetch` | true = 盘中实时拉取，false = 读本地分区（可能滞后） |
| `stale_reason` | 无数据原因：`st_or_delisted` / `no_minute_data` / `repo_unavailable` |
| `quote_enabled` / `quote_mode` | 实时行情是否开启、数据源模式 |
| `quote_age_ms` | 距最后一次成功取数的时间 |
| `is_trading_hours` / `market_phase` | 当前是否连续竞价、时段 |

前端 `StockIntradayChart` 只在**交易时段**展示提示条（不打扰非交易时段）：

- 分钟数据为 0 →「数据源未提供，做T 信号不可用」（黄）
- 实时行情未开启 →「基于落库数据，可能有延迟」（灰）
- `quote_age_ms > 2 分钟` →「实时行情已 N 分钟未更新（数据源可能断供）」（黄）
- 最后一根分钟K落后当前时间 > 10 分钟 →「分时数据停在 HH:MM」（黄）

### 8.2 模拟盘虚拟资金标识

`VirtualFundNotice` 组件在三处常驻：对比视图页头下、单账户面板总览卡上方、新建虚拟账户页。文案明确「资金由系统发放、按真实行情模拟撮合、收益不代表实盘结果」。

### 8.3 免责声明

- 登录页底部：完整声明（研究工具、不构成投资建议、模拟盘虚拟资金、第三方数据可能延迟）
- 应用内左侧栏底部：常驻一行「仅供研究 · 信号不构成投资建议」（图标条模式下隐藏）

## 9. 后续待办

- [x] 端口收敛到 127.0.0.1 + 启动参数固化成 `scripts/run_container.sh`
- [x] 发版流程固化成 `scripts/local_deploy.sh`（含 `--commit` 镜像固化）
- [x] 本机可用性探测（10 分钟一次 + 连续失败弹通知，`scripts/watch_health.sh`）
- [ ] 外部 uptime 监控（覆盖整机离线/睡眠，掉线通知到邮箱或微信）
- [x] 做T 信号与实时数据的「数据源断供」显式提示（`data_status` + 分时图提示条）
- [x] 模拟盘虚拟资金标识常驻（`VirtualFundNotice` 三处）
- [x] 统一免责声明（登录页底部 + 侧栏常驻）
- [ ] 迁移常开主机（云服务器或家用 NAS），脱离笔记本
- [ ] 清理历史测试账号（users 表里 `test_free_*`、`test_reg_*` 等）
