#!/usr/bin/env bash
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
HB=/home/lab/hbase-2.4.18

echo "=== 全部停掉 ==="
for p in HMaster HRegionServer HQuorumPeer; do pkill -9 -f "$p" 2>/dev/null || true; done
sleep 2
hadoop fs -rm -r -f /hbase >/dev/null 2>&1 || true

echo "=== hbase-env.sh 最小化 ==="
cat > "$HB/conf/hbase-env.sh" <<EOF
export JAVA_HOME=$JAVA_HOME
export HBASE_MANAGES_ZK=true
export HBASE_DISABLE_HADOOP_CLASSPATH_LOOKUP=true
export HBASE_LOG_DIR=$HB/logs
EOF
chown lab:lab "$HB/conf/hbase-env.sh"
cat "$HB/conf/hbase-env.sh" | sed 's/^/  /'

echo
echo "=== 启动 ==="
su lab -c "export JAVA_HOME=$JAVA_HOME HADOOP_HOME=$HADOOP_HOME HBASE_HOME=$HB; $HB/bin/start-hbase.sh" 2>&1 | grep -avE 'SLF4J' | tail -4

echo
echo "=== 等 120s ==="
for i in $(seq 1 24); do
  sleep 5
  if curl -s -o /dev/null -w '' --max-time 2 http://127.0.0.1:16010/ 2>/dev/null; then
    echo "  端口通了（$((i*5))s）"; break
  fi
done

echo
echo "=== jps ==="
jps | grep -E 'HMaster|HRegionServer|HQuorumPeer' | sed 's/^/  /'

echo
echo "=== 报错 ==="
grep -aE 'ERROR|FATAL|Exception' "$HB/logs"/hbase-lab-master-Rockwell.log 2>/dev/null | grep -av SLF4J | tail -6 | sed 's/^/  /'

echo
echo "=== status ==="
echo "status" | timeout 40 "$HB/bin/hbase" shell 2>&1 \
  | grep -avE '^(SLF4J|log4j|WARN|HBase Shell|Use |Version|Took|For )' | grep -a . | head -10
