#!/usr/bin/env bash
echo "=== mr3 日志中的命令与错误 ==="
grep -a -n -E 'Unrecognized|cmdenv|-files|Streaming Command Failed|ERROR' /tmp/m_mr3.log | tail -12
echo
echo "=== mr3b 那段脚本 ==="
sed -n '176,196p' /home/lab/playmate/hadoop/run_cluster.sh
