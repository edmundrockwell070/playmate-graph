#!/usr/bin/env bash
HH=/home/lab/hadoop-3.3.6
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=$HH
export HADOOP_CONF_DIR=$HH/etc/hadoop

echo "=== 启动 RM ==="
systemctl start hadoop-resourcemanager
sleep 14
echo "  resourcemanager: $(systemctl is-active hadoop-resourcemanager)"

echo
echo "=== 启动 NM ==="
systemctl start hadoop-nodemanager
sleep 14
echo "  nodemanager: $(systemctl is-active hadoop-nodemanager)"

echo
echo "=== jps ==="
jps

echo
echo "=== 端口 ==="
ss -lnt 2>/dev/null | grep -E '9000|9870|8032|8088|8042' | awk '{print "  " $4}'

echo
echo "=== yarn node -list ==="
timeout 25 "$HH/bin/yarn" node -list 2>&1 | tail -3

echo
echo "=== HDFS 根目录 ==="
timeout 20 "$HH/bin/hadoop" fs -ls / 2>&1 | head -5
