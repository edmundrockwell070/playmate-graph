#!/usr/bin/env bash
# 通过 systemd 启动 Hadoop
HH=/home/lab/hadoop-3.3.6
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=$HH
export HADOOP_CONF_DIR=$HH/etc/hadoop

echo "=== 启动 HDFS ==="
systemctl start hadoop-namenode hadoop-datanode hadoop-secondarynamenode
sleep 10
for s in hadoop-namenode hadoop-datanode hadoop-secondarynamenode; do
  printf "  %-30s %s\n" "$s" "$(systemctl is-active $s)"
done

echo
echo "=== 等 NameNode 出安全模式 ==="
for i in $(seq 1 30); do
  if timeout 8 "$HH/bin/hdfs" dfsadmin -safemode get 2>/dev/null | grep -q OFF; then
    echo "  OFF（${i} 次探测）"; break
  fi
  sleep 2
done

echo
echo "=== 启动 YARN ==="
systemctl start hadoop-resourcemanager
sleep 8
systemctl start hadoop-nodemanager
sleep 8
for s in hadoop-resourcemanager hadoop-nodemanager; do
  printf "  %-30s %s\n" "$s" "$(systemctl is-active $s)"
done

echo
echo "=== jps ==="
jps

echo
echo "=== yarn node -list ==="
timeout 25 "$HH/bin/yarn" node -list 2>&1 | tail -3

echo
echo "=== HDFS ==="
timeout 20 "$HH/bin/hadoop" fs -ls / 2>&1 | head -4
