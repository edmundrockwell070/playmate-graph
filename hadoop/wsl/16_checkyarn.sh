#!/usr/bin/env bash
HH=/home/lab/hadoop-3.3.6
echo "=== bin 目录 ==="
ls -l "$HH/bin/" | head -20
echo
echo "=== 直接跑 yarn ==="
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=$HH
export HADOOP_CONF_DIR=$HH/etc/hadoop
timeout 30 "$HH/bin/yarn" node -list 2>&1 | tail -5
echo "rc=$?"
echo
echo "=== 是否有卡住的进程 ==="
pgrep -af 'run_cluster.sh' | head -3
pgrep -af 'yarn' | grep -v grep | head -5
