#!/usr/bin/env bash
# 蜡烛仔内测站可用性探测：每 10 分钟检查公网健康端点与本机端口。
# 连续 3 次失败才弹通知，避免网络抖动刷屏；所有结果写日志。
# 注意：本机睡死时脚本也不会跑，这只覆盖"电脑醒着但服务挂了"的情况。
set -uo pipefail

PUBLIC_URL="https://beta.lazhuzai.com/api/accounts/status"
LOCAL_URL="http://127.0.0.1:3018/api/accounts/status"
BASE="/Users/yujian/aicoding/aistock/backups"
LOG="$BASE/health.log"
STATE="$BASE/.health_fail_count"
THRESHOLD=3

mkdir -p "$BASE"

fails="$(cat "$STATE" 2>/dev/null || echo 0)"

pub_code="$(curl -s -m 10 -o /dev/null -w '%{http_code}' "$PUBLIC_URL" || echo 000)"
local_code="$(curl -s -m 5 -o /dev/null -w '%{http_code}' "$LOCAL_URL" || echo 000)"

echo "[$(date '+%F %T')] public=$pub_code local=$local_code" >>"$LOG"

if [ "$pub_code" = "200" ] && [ "$local_code" = "200" ]; then
  [ "$fails" != "0" ] && echo "[$(date '+%F %T')] RECOVERED after $fails fail(s)" >>"$LOG"
  echo 0 >"$STATE"
  exit 0
fi

fails=$((fails + 1))
echo "$fails" >"$STATE"
echo "[$(date '+%F %T')] FAIL #$fails public=$pub_code local=$local_code" >>"$LOG"

if [ "$fails" -ge "$THRESHOLD" ]; then
  osascript -e "display notification \"连续 ${fails} 次探测失败（public=${pub_code} local=${local_code}）\" with title \"蜡烛仔内测站异常\" subtitle \"$PUBLIC_URL\"" >/dev/null 2>&1 || true
fi

exit 1
