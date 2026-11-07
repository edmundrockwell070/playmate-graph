#!/usr/bin/env bash
# 彻底重启 HDFS + YARN
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop
export PATH=$PATH:$HADOOP_HOME/bin:$HADOOP_HOME/sbin

echo "=== 清理残留 CLI 进程 ==="
pkill -f ApplicationCLI 2>/dev/null && echo "  killed ApplicationCLI" || echo "  none"
pkill -f NodeCLI 2>/dev/null && echo "  killed NodeCLI" || echo "  none"
sleep 1

echo
echo "=== 停止服务（容忍失败）==="
stop-yarn.sh 2>&1 | tail -3
stop-dfs.sh 2>&1 | tail -3
sleep 3

echo
echo "=== 强制清理残留 Java 进程 ==="
for p in ResourceManager NodeManager NameNode DataNode SecondaryNameNode; do
  if pgrep -f "$p" >/dev/null 2>&1; then
    pkill -9 -f "$p" 2>/dev/null && echo "  killed $p"
    sleep 1
  fi
done

echo
echo "=== 启动 HDFS ==="
start-dfs.sh 2>&1 | tail -6

echo
echo "=== 等 NameNode 就绪 ==="
for i in $(seq 1 40); do
  if hdfs dfsadmin -safemode get 2>/dev/null | grep -q 'OFF'; then
    echo "  安全模式关闭（${i}次探测）"
    break
  fi
  sleep 2
done

echo
echo "=== 启动 YARN ==="
start-yarn.sh 2>&1 | tail -6

echo
echo "=== 等 NodeManager 注册 ==="
for i in $(seq 1 40); do
  if timeout 15 yarn node -list 2>/dev/null | grep -q RUNNING; then
    echo "  NodeManager RUNNING（${i}次探测）"
    break
  fi
  sleep 3
done

echo
echo "=== 最终状态 ==="
jps
echo
timeout 30 yarn node -list 2>&1 | tail -3
echo
hadoop fs -ls / 2>&1 | head -4
