# Windows 生产机部署(Mac 开发 → Win 对外)

> 首次搭建于 2026-12-31。目标: 本机 MacBook 做开发, Windows 机(DESKTOP-0CTLLG4)当生产环境对外,
> 改完代码一条命令推到 Windows 重建。

## 一、整体链路

```
Mac 改代码  --rsync-->  UU远程端口映射(127.0.0.1:2222)  -->  Win WSL2 sshd  -->  docker compose 重建
浏览器预览  <--http----  UU远程端口映射(127.0.0.1:13018) <--  Win 宿主机 3018  <--  容器
```

代码是 `COPY` 进镜像的, 所以**任何代码改动都要重建镜像**(有 layer 缓存时约 1~2 分钟, 首次约 10 分钟)。
数据是 bind mount(`./data:/app/data`), 改数据不需要重建。

## 二、一次性搭建(已完成, 换机器时照做)

1. Windows 装 Docker Desktop: **Per-user installation + WSL 2**(不要选 Docker VMM, 否则没有 WSL 发行版),
   先在管理员 PowerShell 跑 `wsl --install` 启用 Virtual Machine Platform 并重启。
   装完 Settings 里勾开机自启、`Resources → WSL Integration` 勾上 Ubuntu。
2. WSL 里装 sshd 与同步工具:

```bash
sudo apt install -y openssh-server rsync git
sudo sed -i 's/^#\?Port .*/Port 2222/' /etc/ssh/sshd_config
# /etc/wsl.conf 里加 [boot] systemd=true, 然后 wsl --terminate Ubuntu 重启
sudo systemctl enable --now ssh
```

3. Mac 侧公钥写进 WSL 的 `/root/.ssh/authorized_keys`(当前用的是 `~/.ssh/id_ed25519_aistock_win`)。
4. UU远程设备卡片 →「端口映射」, 建两条 TCP 规则:

| 名称 | 本地端口 | 目标地址 | 目标端口 | 用途 |
|---|---|---|---|---|
| wsl-ssh | 2222 | 127.0.0.1 | 2222 | SSH/rsync 通道 |
| web | 13018 | 127.0.0.1 | 3018 | Mac 浏览器预览线上页面 |

5. Mac 的 `~/.ssh/config`:

```
Host aistock-win
  HostName 127.0.0.1
  Port 2222
  User root
  IdentityFile ~/.ssh/id_ed25519_aistock_win
```

6. 首次: `rsync` 代码 + 数据, 然后 `docker compose up -d --build`; 远端 `~/tick-stock-panel/.env` 从
   `.env.example` 复制并填 `AUTH_PASSWORD`。

## 三、日常更新

```bash
./scripts/deploy-remote.sh              # 同步代码 + 重建 + 重启(最常用)
./scripts/deploy-remote.sh --code-only  # 只同步代码
./scripts/deploy-remote.sh --status     # 看容器状态和最近日志
./scripts/deploy-remote.sh --data       # 单向同步数据(先停容器)
./scripts/deploy-remote.sh --logs       # 跟踪日志
```

Mac 浏览器打开 <http://127.0.0.1:13018> 就是 Windows 上那一份, 端口映射通了就能看。

## 四、坑位记录

- **`--delete` 必须排除 `/.env` 和 `/data/`**: 前者会被删掉导致 `env file not found`;
  后者写错成 `data/`(不带前导斜杠)会连带排除 `frontend/src/components/data/`,
  前端 `pnpm build` 报 `Cannot find module '@/components/data/Skeleton'`。
- **数据只单向 Mac → Win**, Windows 是唯一写入方(抓行情/写 SQLite)。反向回传要先 `docker compose stop app`。
- **apt 镜像**: 该机器访问 `mirrors.aliyun.com` 实测只有 ~25KB/s, 清华源 ~8MB/s。
  Dockerfile 已参数化, 慢的时候这样构建:
  `docker compose build --build-arg APT_MIRROR=mirrors.tuna.tsinghua.edu.cn`
- **UU 端口映射不是对外入口**: 它只打通主控端↔被控端, 且依赖 UU 客户端 / Mac 在线。
  公网访客走 Cloudflare Tunnel(见下一节), 与 Mac 完全无关。
- **容器自启**: compose 已有 `restart: unless-stopped`, 但前提是 Docker Desktop 开机自启已勾选。
- **老 CPU**: 报 `avx2/fma` 缺失或 `exit 132` 时, `.env` 里设 `BACKEND_EXTRAS=legacy-cpu`(需要回测再加 `backtest`)。

## 五、对外访问(Cloudflare Tunnel)

公网链路: 访客 → Cloudflare 边缘 → 隧道 → Win WSL cloudflared → 宿主 3018 → 容器。
**不经过 Mac、不经过 UU 端口映射**, 所以 Mac 关机或断网不影响用户访问。

已建对象(2026-12-31):

| 项 | 值 |
|---|---|
| 隧道名 / ID | `aistock-win` / `86c89692-44d2-4444-8e5c-b347a0f64aa2` |
| 绑定的主机名 | `lazhuzai.com`、`www.lazhuzai.com`、`beta.lazhuzai.com`(CNAME → 隧道, Cloudflare 代理开启) |
| systemd 单元 | `aistock-tunnel.service`(WSL 内, `Restart=always`) |
| 启动脚本 | `/usr/local/bin/aistock-tunnel-start.sh` |
| 凭据 | `/root/.cloudflared/cert.pem`、`/root/.cloudflared/<ID>.json` |

为什么启动脚本每次都重写 `config.yml`: WSL2 到宿主的网关地址(172.x.x.1)重启后会变,
写死 IP 会导致隧道在线但回源 502, 所以脚本每次用 `ip route show default` 取当前网关。

常用命令(在 WSL 里):

```bash
systemctl status aistock-tunnel --no-pager     # 看连接数(正常应有 1~2 条 Registered)
journalctl -u aistock-tunnel -f                # 跟踪日志
cloudflared tunnel list                        # 所有隧道(`tsp-web` 是旧的 beta 隧道, 已停用, 仅作回滚)
cloudflared tunnel route dns aistock-win 新域名  # 追加主机名后需在 ingress 里补一条
```

**可靠性前提**: 隧道和容器都运行在这个 Windows 用户的会话里(Docker Desktop 需要登录态),
所以「重启即恢复」依赖 Windows 自动登录 + Docker Desktop 开机自启。
只重启不登录, 公网站点会一直 502。

**验证方式**: 本机开了 TUN/代理时 `dig` 会返回 198.18.x 的假 IP, DNS 结果不可信。
要确认回源到哪台机器, 用带标记的请求 + 容器日志对照:

```bash
curl -s -o /dev/null -w "%{http_code}\n" "https://lazhuzai.com/?probe=tunnel-check"
ssh aistock-win 'docker logs --since 2m TickFlow_Stock_Panel | grep probe=tunnel-check'
```

## 六、数据归属: Windows 为主

两端职责固定, 避免双向打架:

| 数据 | 方向 | 说明 |
|---|---|---|
| 代码 | Mac → Win | `deploy-remote.sh`(rsync) / git |
| 行情、K线、回测结果等业务数据 | Mac → Win(仅首次或补历史) | Windows 是运行时唯一写入方, 抓取与增量都落在这边 |
| **账号库 `user_data/`** | **Win → Mac(只读快照)** | 线上注册、权限变更都发生在 Windows; 本机只拉下来用于开发调试 |

账号库同步:

```bash
./scripts/deploy-remote.sh --pull-users
```

实现要点: 不直接 rsync 活的 `users.db`(WAL 未 checkpoint 时会拷出半截数据),
而是在容器里用 sqlite 的 `backup` API 生成一致性快照, 再拷回本机; 落地前会
`docker stop tsp`、删掉旧的 `users.db-wal/-shm`, 并把本机原库备份成 `users.db.bak-<时间戳>`。

反向操作(把本机账号推到线上)请**不要**做——`--data` 已排除 `user_data/`,
真要造账号请在线上站点注册, 再用 `--pull-users` 拉回本机。

## 七、beta 站点切到 Windows(2026-12-31)

结论先说: **`beta.lazhuzai.com` 的源站原本就是这台 Mac**——Mac 上有个 LaunchAgent
`com.cloudflare.tsp-web`(`KeepAlive`+`RunAtLoad`)跑着 `cloudflared tunnel run tsp-web`,
回源到本机 `tsp` 容器。所以「beta 有独立账号库、切过去会丢账号」这个风险并不存在:
beta 与 Mac 本地用的是同一份 `data/user_data/users.db`, 已经通过 `--pull-users` 复制到 Win。

切换做了四件事, 全部在命令行完成:

1. Win 的 `/usr/local/bin/aistock-tunnel-start.sh` 里给 ingress 增加一条
   `beta.lazhuzai.com → http://<WSL网关>:3018`, 重启 `aistock-tunnel.service`;
2. `cloudflared tunnel route dns --overwrite-dns aistock-win beta.lazhuzai.com`
   —— `--overwrite-dns` 覆盖原有指向 `tsp-web` 的 CNAME, 不需要 API Token;
3. 停用 Mac 上的旧隧道守护:
   ```bash
   launchctl disable gui/$(id -u)/com.cloudflare.tsp-web
   launchctl bootout  gui/$(id -u)/com.cloudflare.tsp-web
   launchctl unload -w ~/Library/LaunchAgents/com.cloudflare.tsp-web.plist  # 若上面没生效
   ```
   plist 文件**保留在原处**(`~/Library/LaunchAgents/com.cloudflare.tsp-web.plist`), 只是被禁用。
4. 验证: `beta` 首页的构建指纹从旧的 `index-D5DQyXkd.js` 变成 Win 上的
   `index-DHOw3MAi.js`, 且带标记请求能在 Win 容器日志里查到。

现在三个域名(`lazhuzai.com`、`www`、`beta`)全部由 Win 提供, Mac 关机/断网不影响访问。

回滚(万一 Win 那边出问题):

```bash
# 1. Mac 上恢复旧隧道
launchctl enable  gui/$(id -u)/com.cloudflare.tsp-web
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.cloudflare.tsp-web.plist
# 2. 把 beta 的 CNAME 指回旧隧道
ssh aistock-win '/usr/local/bin/cloudflared tunnel route dns --overwrite-dns tsp-web beta.lazhuzai.com'
```

注意 `launchctl unload` 在这台机器上可能报 `Input/output error`, 属正常(新 API 的
`bootout` 已生效), 以 `launchctl list | grep tsp-web` 为空为准。
