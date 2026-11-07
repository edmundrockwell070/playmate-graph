#!/usr/bin/env bash
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HBASE_HOME=/home/lab/hbase-2.4.18
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$HBASE_HOME/bin:$PATH

echo "=== 启动 HBase ==="
$HBASE_HOME/bin/start-hbase.sh 2>&1 | tail -6

echo
echo "=== 等待 Master 就绪 ==="
for i in $(seq 1 40); do
  sleep 3
  if curl -s --max-time 2 http://127.0.0.1:16010/ >/dev/null 2>&1; then
    echo "  Master 就绪（${i}×3s）"
    break
  fi
done

echo
echo "=== jps ==="
jps

echo
echo "=== status ==="
echo "status" | timeout 40 $HBASE_HOME/bin/hbase shell 2>&1 | grep -avE '^(SLF4J|log4j|WARN|HBase Shell)' | head -20
