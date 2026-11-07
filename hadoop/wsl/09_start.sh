#!/usr/bin/env bash
# 第 8 步：启动 HDFS + YARN，并验证
set -x
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop
export YARN_CONF_DIR=$HADOOP_CONF_DIR
export PATH=$PATH:$HADOOP_HOME/bin:$HADOOP_HOME/sbin

echo "=== 当前进程 ==="
jps

echo
echo "=== 启动 HDFS ==="
su lab -c "start-dfs.sh" 2>&1 | tail -20

echo
echo "=== 等待 NameNode 退出安全模式 ==="
for i in $(seq 1 30); do
  if hdfs dfsadmin -safemode get 2>/dev/null | grep -q 'Safe mode is OFF'; then
    echo "  安全模式已关闭（${i}s）"
    break
  fi
  sleep 2
done
hdfs dfsadmin -safemode get 2>&1 | tail -1

echo
echo "=== 启动 YARN ==="
su lab -c "start-yarn.sh" 2>&1 | tail -20

echo
echo "=== 等待 ResourceManager ==="
for i in $(seq 1 30); do
  if yarn node -list 2>/dev/null | grep -q 'RUNNING'; then
    echo "  NodeManager 已注册（${i}s）"
    break
  fi
  sleep 2
done

echo
echo "=== 进程状态 ==="
jps

echo
echo "=== HDFS 根目录 ==="
hadoop fs -ls / 2>&1 | head -5

echo
echo "=== YARN 节点 ==="
yarn node -list 2>&1 | tail -5
