#!/usr/bin/env bash
# 蜡烛仔容器启动脚本：固化 docker run 参数，替代手工命令。
# 与旧版差异：默认只绑定回环地址（127.0.0.1），公网访问统一走 Cloudflare Tunnel，
# 不再把 3018 暴露给局域网。
#
# 用法：
#   ./scripts/run_container.sh           # 首次启动
#   ./scripts/run_container.sh --force   # 删除并重建同名容器
#
# 可用环境变量覆盖：NAME / IMAGE / DATA_DIR / PORT / BIND
set -euo pipefail

NAME="${NAME:-tsp}"
IMAGE="${IMAGE:-tsp-secondary:dev}"
DATA_DIR="${DATA_DIR:-/Users/yujian/aicoding/aistock/tsp-data}"
PORT="${PORT:-3018}"
BIND="${BIND:-127.0.0.1}"

if docker ps -a --format '{{.Names}}' | grep -qx "$NAME"; then
  if [ "${1:-}" != "--force" ]; then
    echo "容器 $NAME 已存在；如需重建请执行：$0 --force" >&2
    exit 1
  fi
  echo "删除旧容器 $NAME ..."
  docker rm -f "$NAME" >/dev/null
fi

echo "启动 ${NAME}：${BIND}:${PORT} -> 3018，数据目录 ${DATA_DIR}"
docker run -d \
  --name "$NAME" \
  --restart unless-stopped \
  -p "${BIND}:${PORT}:3018" \
  -v "${DATA_DIR}:/app/data" \
  -e TZ=Asia/Shanghai \
  "$IMAGE" >/dev/null

echo "已启动，等待后端就绪（最多 90 秒）..."
for i in $(seq 1 18); do
  code="$(curl -s -o /dev/null -w '%{http_code}' "http://${BIND}:${PORT}/api/accounts/status" || true)"
  if [ "$code" = "200" ]; then
    echo "就绪：http://${BIND}:${PORT} (第 ${i} 次探测)"
    docker port "$NAME"
    exit 0
  fi
  sleep 5
done

echo "启动后 90 秒仍未就绪，请检查：docker logs --tail 50 $NAME" >&2
exit 1
