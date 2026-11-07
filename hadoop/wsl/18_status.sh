#!/usr/bin/env bash
HH=/home/lab/hadoop-3.3.6
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=$HH
export HADOOP_CONF_DIR=$HH/etc/hadoop

echo "=== jps ==="
jps
echo
echo "=== 8088 端口 ==="
(ss -lntp 2>/dev/null || netstat -lntp 2>/dev/null) | grep -E '8088|8032|8042|9870|9000' || echo "  无监听"
echo
echo "=== yarn node -list ==="
timeout 25 "$HH/bin/yarn" node -list 2>&1 | tail -5
echo "rc=$?"
echo
echo "=== RM 是否活着（HTTP）==="
curl -s -o /dev/null -w "  8088 -> HTTP %{http_code}\n" --max-time 6 http://localhost:8088/ 2>&1
echo
echo "=== NM 日志里的注册信息 ==="
grep -a 'Registered\|Successfully registered\|NodeManager registration' "$HH/logs/hadoop-lab-nodemanager-Rockwell.log" 2>/dev/null | tail -3
echo
echo "=== RM 日志里的 NM 注册 ==="
grep -a 'NodeManager from node\|Registered node\|RMNodeImpl: Node' "$HH/logs/hadoop-lab-resourcemanager-Rockwell.log" 2>/dev/null | tail -3
