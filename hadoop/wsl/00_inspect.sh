#!/usr/bin/env bash
# 只读检查：确认当前状态，不做任何修改
echo "======== OS / 资源 ========"
. /etc/os-release && echo "$PRETTY_NAME  (kernel $(uname -r))"
echo "mem: $(free -g | awk '/^Mem:/{print $2"G total / "$7"G avail"}')"
echo "disk: $(df -h / | awk 'NR==2{print $4" avail on "$6}')"
echo "cpus: $(nproc)"

echo
echo "======== 已有软件 ========"
for c in java javac ssh sshd rsync curl tar; do
  printf '  %-8s ' "$c"
  if command -v "$c" >/dev/null 2>&1; then command -v "$c"; else echo "MISSING"; fi
done
echo "  java version:"
java -version 2>&1 | sed 's/^/    /' || echo "    (none)"

echo
echo "======== 是否已装 Hadoop ========"
ls -d /home/lab/hadoop* /opt/hadoop* /usr/local/hadoop* 2>/dev/null || echo "  (未安装)"
grep -n 'HADOOP_HOME' /home/lab/.bashrc 2>/dev/null || echo "  .bashrc 无 HADOOP_HOME"

echo
echo "======== /etc/wsl.conf 现状 ========"
if [ -f /etc/wsl.conf ]; then cat /etc/wsl.conf; else echo "  (不存在)"; fi

echo
echo "======== systemd 状态 ========"
echo "  pid1: $(ps -p 1 -o comm=)"
systemctl is-system-running 2>&1 | sed 's/^/  systemctl: /' || echo "  systemd 未启用"

echo
echo "======== ssh 密钥 ========"
ls -l /home/lab/.ssh/ 2>/dev/null || echo "  (无 ~/.ssh)"

echo
echo "======== 项目数据可读性 ========"
P="/mnt/c/Users/32137/Desktop/产品开发实践/playmate-graph"
[ -d "$P" ] && echo "  project OK: $(du -sh "$P" | cut -f1)" || echo "  project MISSING"
[ -f "$P/data/raw/kg_games.jsonl" ] && echo "  raw jsonl: $(wc -l < "$P/data/raw/kg_games.jsonl") lines"

echo
echo "======== 已有 venv ========"
[ -x /home/lab/pmgvenv/bin/python ] && echo "  /home/lab/pmgvenv OK" || echo "  (无)"
echo
echo "======== 正在跑的后端 ========"
pgrep -af "app.py" | grep -v pgrep || echo "  (无)"
