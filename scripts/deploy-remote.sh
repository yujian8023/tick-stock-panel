#!/usr/bin/env bash
# 把本机(macOS 开发机)的代码/数据同步到 Windows 生产机并重建容器。
#
# 链路: Mac → UU远程「端口映射」(本地 2222 → 被控端 127.0.0.1:2222) → WSL2 sshd → docker compose
# 依赖: 本机 ~/.ssh/config 里有 `Host aistock-win`; 被控端已装 Docker Desktop + WSL2 Ubuntu。
# 说明: 详细步骤与注意事项见 docs/remote-deploy-windows.md
#
# 用法:
#   ./scripts/deploy-remote.sh              # 同步代码 + 重建镜像 + 重启容器(日常更新)
#   ./scripts/deploy-remote.sh --code-only  # 只同步代码, 不动容器
#   ./scripts/deploy-remote.sh --data       # 单向同步数据(会先停容器, 4GB 级)
#   ./scripts/deploy-remote.sh --pull-users # 从 Windows 拉账号库(线上为主, 本机只读)
#   ./scripts/deploy-remote.sh --status     # 看远端容器状态与最近日志
#   ./scripts/deploy-remote.sh --logs       # 跟踪远端容器日志
set -euo pipefail

REMOTE="${REMOTE:-aistock-win}"          # ~/.ssh/config 中的主机别名
REMOTE_DIR="${REMOTE_DIR:-tick-stock-panel}"  # 被控端家目录下的项目路径
LOCAL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# 关键: .env 只存在于远端(含 AUTH_PASSWORD), 用 --delete 时必须排除,
# 否则会把线上配置删掉导致 compose 直接报 "env file not found"。
# data/ 也必须按根目录锚定排除, 否则会连带排除 frontend/src/components/data 这种同名目录。
RSYNC_EXCLUDES=(
  --exclude '/data/'
  --exclude '/.env'
  --exclude '/.venv/'
  --exclude 'node_modules/'
  --exclude '__pycache__/'
  --exclude '.DS_Store'
  --exclude '*.pyc'
)

log() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }

rsync_code() {
  log "同步代码 → ${REMOTE}:~/${REMOTE_DIR}"
  rsync -az --delete "${RSYNC_EXCLUDES[@]}" \
    "${LOCAL_DIR}/" "${REMOTE}:~/${REMOTE_DIR}/"
}

rebuild() {
  log "远端重建镜像并重启容器"
  ssh "${REMOTE}" "cd ~/${REMOTE_DIR} && docker compose up -d --build 2>&1 | tail -20"
  status
}

status() {
  log "远端容器状态"
  ssh "${REMOTE}" "cd ~/${REMOTE_DIR} && docker compose ps && echo '--- 最近日志 ---' && docker logs --tail 12 TickFlow_Stock_Panel 2>&1 | tail -12"
}

sync_data() {
  log "同步数据(先停容器避免 SQLite 写冲突)"
  ssh "${REMOTE}" "cd ~/${REMOTE_DIR} && docker compose stop app"
  rsync -a --partial \
    --exclude '.backtest_matrix_cache/' \
    --exclude 'convertible_bond/backups/' \
    --exclude 'user_data/' \
    --exclude '*_bak_*' \
    --exclude '.DS_Store' \
    "${LOCAL_DATA_DIR:-${LOCAL_DIR}/../tsp-data}/" "${REMOTE}:~/${REMOTE_DIR}/data/"
  ssh "${REMOTE}" "cd ~/${REMOTE_DIR} && docker compose start app"
  status
}

# 账号库以 Windows(远端) 为主: 线上注册/改权限都在服务器上做, 本机只拉快照。
# 用 sqlite backup API 取一致性快照, 而不是直接 rsync 活的 .db(WAL 未落盘会读出半截数据)。
pull_users() {
  log "从 ${REMOTE} 拉取账号库(Windows 为主, 本机只读)"
  ssh "${REMOTE}" 'bash -s' <<'REMOTE_STEPS'
set -euo pipefail
C=TickFlow_Stock_Panel
docker exec "$C" python -c "
import sqlite3
s = sqlite3.connect('/app/data/user_data/users.db')
d = sqlite3.connect('/tmp/users.snap')
s.backup(d)
d.close(); s.close()
print('snapshot ok')
"
docker cp "$C:/tmp/users.snap" /tmp/users.snap
docker exec "$C" rm -f /tmp/users.snap
REMOTE_STEPS

  UD="${LOCAL_DATA_DIR:-${LOCAL_DIR}/../tsp-data}/user_data"
  LC="${LOCAL_CONTAINER:-tsp}"
  mkdir -p "${UD}"
  [ -f "${UD}/users.db" ] && cp -a "${UD}/users.db" "${UD}/users.db.bak-$(date +%Y%m%d%H%M)"
  docker stop "${LC}" >/dev/null 2>&1 || true
  rsync -az "${REMOTE}:/tmp/users.snap" "${UD}/users.db"
  rm -f "${UD}/users.db-wal" "${UD}/users.db-shm"   # 旧的 WAL 会和快照冲突
  docker start "${LC}" >/dev/null 2>&1 || true
  log "本机账号数"
  docker exec "${LC}" python -c "
import sqlite3
c = sqlite3.connect('/app/data/user_data/users.db')
print('users =', c.execute('select count(*) from users').fetchone()[0])
" 2>/dev/null || echo "(容器未运行, 跳过校验)"
}

case "${1:-}" in
  --code-only) rsync_code ;;
  --data)      sync_data ;;
  --pull-users) pull_users ;;
  --status)    status ;;
  --logs)      ssh "${REMOTE}" "docker logs -f --tail 100 TickFlow_Stock_Panel" ;;
  ""|--rebuild) rsync_code; rebuild ;;
  *) echo "未知参数: $1"; sed -n '10,19p' "${BASH_SOURCE[0]}"; exit 1 ;;
esac
