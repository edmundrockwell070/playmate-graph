#!/usr/bin/env bash
export HADOOP_HOME=/home/lab/hadoop-3.3.6
L=$HADOOP_HOME/logs
echo "=== 文件列表 ==="
ls -lt "$L" | head -12
echo
echo "=== RM .out 末尾 ==="
tail -n 20 "$L/hadoop-lab-resourcemanager-Rockwell.out" 2>/dev/null || echo "(无)"
echo
echo "=== RM .log 末尾 ==="
tail -n 30 "$L/hadoop-lab-resourcemanager-Rockwell.log" 2>/dev/null || echo "(无)"
echo
echo "=== NM .out 末尾 ==="
tail -n 15 "$L/hadoop-lab-nodemanager-Rockwell.out" 2>/dev/null || echo "(无)"
