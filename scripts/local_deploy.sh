#!/usr/bin/env bash
# 蜡烛仔部署脚本：把工作区改动推到运行中的容器
#   - 后端：只同步 git 状态里显示的后端改动文件（backend/app 下）
#   - 前端：全量构建后覆盖 static
#   - 重启后端并做健康检查（最多 90 秒）
#   - 可选：--commit 把当前容器固化成镜像（否则容器重建会丢改动）
#
# 用法：
#   ./scripts/local_deploy.sh                # 部署并重启
#   ./scripts/local_deploy.sh --commit       # 部署后固化镜像 tag（dev + 日期）
#   ./scripts/local_deploy.sh --fe-only      # 只发前端（不重启后端）
#   ./scripts/local_deploy.sh --be-only      # 只发后端（不构建前端）
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NAME="${NAME:-tsp}"
PORT="${PORT:-3018}"
IMAGE="${IMAGE:-tsp-secondary:dev}"

DO_FE=1
DO_BE=1
DO_COMMIT=0
for arg in "$@"; do
  case "$arg" in
    --commit) DO_COMMIT=1 ;;
    --fe-only) DO_BE=0 ;;
    --be-only) DO_FE=0 ;;
    *) echo "未知参数: $arg" >&2; exit 2 ;;
  esac
done

cd "$ROOT"

if ! docker ps --format '{{.Names}}' | grep -qx "$NAME"; then
  echo "容器 $NAME 未运行；先执行 ./scripts/run_container.sh" >&2
  exit 1
fi

if [ "$DO_FE" = 1 ]; then
  echo "[1/3] 构建前端 ..."
  (cd frontend && npm run build >/dev/null)
  docker cp frontend/dist/index.html "$NAME":/app/static/index.html
  docker cp frontend/dist/assets "$NAME":/app/static/
  echo "      前端静态已更新"
else
  echo "[1/3] 跳过前端"
fi

if [ "$DO_BE" = 1 ]; then
  echo "[2/3] 同步后端改动 ..."
  changed="$(git status --porcelain -- backend/app | awk '{print $2}')"
  if [ -z "$changed" ]; then
    echo "      无后端改动"
  else
    echo "$changed" | while read -r f; do
      [ -f "$ROOT/$f" ] || continue
      rel="${f#backend/}"
      docker cp "$ROOT/$f" "$NAME:/app/$rel"
      echo "      + $f"
    done
    echo "      重启后端 ..."
    docker exec "$NAME" sh -c 'kill 1' >/dev/null 2>&1 || true
    # 等旧进程真正退出（端口不可达），否则健康检查会误判「第 1 次就绪」
    for i in $(seq 1 15); do
      code="$(curl -s -m 2 -o /dev/null -w '%{http_code}' "http://127.0.0.1:${PORT}/api/accounts/status" || true)"
      [ "$code" = "000" ] && break
      sleep 1
    done
    echo "      旧进程已退出"
  fi
else
  echo "[2/3] 跳过后端（静态文件覆盖即时生效，无需重启）"
fi

echo "[3/3] 健康检查 ..."
for i in $(seq 1 18); do
  code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${PORT}/api/accounts/status" || true)"
  if [ "$code" = "200" ]; then
    echo "      就绪（第 ${i} 次探测）"
    break
  fi
  if [ "$i" = 18 ]; then
    echo "      90 秒仍未就绪，请查：docker logs --tail 50 $NAME" >&2
    exit 1
  fi
  sleep 5
done

if [ "$DO_COMMIT" = 1 ]; then
  tag="${IMAGE}-$(date +%Y%m%d)"
  docker commit "$NAME" "$IMAGE" >/dev/null
  docker tag "$IMAGE" "$tag"
  echo "      已固化镜像：$IMAGE + $tag"
fi
