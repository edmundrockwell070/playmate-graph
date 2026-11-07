#!/usr/bin/env bash
# 直接启动 YARN（跳过 stop 步骤，避免挂起）
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop

cd "$HADOOP_HOME/sbin" || exit 1

echo "=== 启动 resourcemanager ==="
./yarn-daemon.sh start resourcemanager 2>&1 | tail -3

echo "=== 启动 nodemanager ==="
./yarn-daemon.sh start nodemanager 2>&1 | tail -3

echo
echo "=== 等待注册 ==="
for i in $(seq 1 30); do
  sleep 3
  if timeout 10 "$HADOOP_HOME/bin/yarn" node -list 2>/dev/null | grep -q RUNNING; then
    echo "  NodeManager RUNNING（等待 $((i*3))s）"
    break
  fi
  [ "$i" -eq 30 ] && echo "  超时未注册"
done

echo
echo "=== jps ==="
jps
echo
echo "=== yarn node -list ==="
timeout 20 "$HADOOP_HOME/bin/yarn" node -list 2>&1 | tail -3
