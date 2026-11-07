#!/usr/bin/env bash
# 用集群产出的数据启动后端，供 Windows 访问
VENV="$HOME/pmgvenv"
LOG=/tmp/pmg_api.log
P=/home/lab/playmate

pkill -f "backend/app.py" 2>/dev/null
pkill -f uvicorn 2>/dev/null
sleep 1

[ -x "$VENV/bin/python" ] || { echo "venv 不存在: $VENV"; exit 1; }

cd "$P/backend" || exit 1
export DATA_MODE=local

# systemd-run 让进程脱离当前 wsl.exe 会话，避免会话结束被杀
systemctl reset-failed pmg-api 2>/dev/null || true
pkill -f "app.py" 2>/dev/null

setsid nohup "$VENV/bin/python" app.py > "$LOG" 2>&1 < /dev/null &
disown 2>/dev/null || true

for i in $(seq 1 30); do
  sleep 1
  if curl -s -o /dev/null --max-time 2 http://127.0.0.1:8000/api/health 2>/dev/null; then
    echo "后端就绪（${i}s）"
    break
  fi
done

echo
echo "=== health ==="
curl -s --max-time 5 http://127.0.0.1:8000/api/health
echo
echo "=== 日志 ==="
tail -6 "$LOG"
echo
echo "=== 进程 ==="
pgrep -af "app.py" | head -2
