#!/usr/bin/env bash
# 清理僵死进程并干净重启 YARN
HH=/home/lab/hadoop-3.3.6
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=$HH
export HADOOP_CONF_DIR=$HH/etc/hadoop

echo "=== 1. 杀掉僵死进程 ==="
for pat in 'stop-yarn.sh' 'stop-dfs.sh' 'run_cluster.sh' 'NodeCLI' 'ApplicationCLI' 'ListClusterNodes'; do
  if pgrep -f "$pat" >/dev/null 2>&1; then
    pkill -9 -f "$pat" && echo "  killed: $pat"
    sleep 1
  fi
done

echo
echo "=== 2. 当前位置进程 ==="
jps

echo
echo "=== 3. 启动 RM + NM ==="
cd "$HH/sbin" || exit 1
./yarn-daemon.sh start resourcemanager >/dev/null 2>&1
sleep 6
./yarn-daemon.sh start nodemanager >/dev/null 2>&1
sleep 8

echo "=== 4. 状态 ==="
jps
echo
echo "=== 5. 节点列表（最多等 45s）==="
for i in $(seq 1 15); do
  OUT=$(timeout 8 "$HH/bin/yarn" node -list 2>/dev/null)
  if echo "$OUT" | grep -q RUNNING; then
    echo "$OUT" | tail -2
    echo "  -> OK（第 ${i} 次探测）"
    exit 0
  fi
  sleep 3
done
echo "  -> 未就绪"
timeout 10 "$HH/bin/yarn" node -list 2>&1 | tail -3
exit 1
