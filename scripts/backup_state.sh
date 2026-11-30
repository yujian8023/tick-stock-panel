#!/usr/bin/env bash
# 蜡烛仔内测版：业务状态每日备份（用户库 / 偏好 / 模拟盘 / 提醒 / 任务 / 注册闸门）
# 只备份可变的业务状态，不备份可重建的行情缓存（kline_*、cache 等约 3GB）。
# 保留最近 KEEP 份，超出自动删除。
set -uo pipefail

BASE="/Users/yujian/aicoding/aistock"
SRC="$BASE/tsp-data"
DST="$BASE/backups/state"
KEEP=14
LOG="$BASE/backups/backup.log"

mkdir -p "$DST" "$(dirname "$LOG")"

TS="$(date +%Y%m%d-%H%M%S)"
OUT="$DST/state-$TS.tar.gz"

cd "$SRC" || { echo "[$(date '+%F %T')] ERROR 数据目录不存在: $SRC" >>"$LOG"; exit 1; }

FILES=(user_data job_store)
for extra in register_invite_code.txt capabilities.json; do
  [ -e "$extra" ] && FILES+=("$extra")
done

if tar -czf "$OUT" --exclude='user_data/ai_cache' "${FILES[@]}" 2>>"$LOG"; then
  SIZE="$(du -h "$OUT" | cut -f1)"
  echo "[$(date '+%F %T')] OK $SIZE $OUT" >>"$LOG"
else
  echo "[$(date '+%F %T')] ERROR 打包失败" >>"$LOG"
  exit 1
fi

# 轮转：只保留最近 KEEP 份
ls -1t "$DST"/state-*.tar.gz 2>/dev/null | tail -n +$((KEEP + 1)) | while read -r old; do
  rm -f "$old"
  echo "[$(date '+%F %T')] PRUNE $old" >>"$LOG"
done
