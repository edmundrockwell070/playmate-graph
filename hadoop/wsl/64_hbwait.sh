#!/usr/bin/env bash
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HBASE_HOME=/home/lab/hbase-2.4.18
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$HBASE_HOME/bin:$PATH

echo "=== 等待 HBase 完全就绪（最多 150s）==="
for i in $(seq 1 30); do
  sleep 5
  S=$(echo "status" | timeout 25 $HBASE_HOME/bin/hbase shell 2>/dev/null | grep -acE 'servers|active master')
  if [ "$S" -gt 0 ]; then
    echo "  就绪（$((i*5))s）"
    break
  fi
done

echo
echo "=== Master 日志尾部 ==="
tail -12 "$HBASE_HOME/logs"/hbase-lab-master-Rockwell.log 2>/dev/null | grep -avE 'SLF4J' | sed 's/^/  /'

echo
echo "=== HDFS /hbase ==="
hadoop fs -ls /hbase 2>/dev/null | head -6 | awk '{print "  " $8}'

echo
echo "=== status ==="
echo "status" | timeout 40 $HBASE_HOME/bin/hbase shell 2>&1 | grep -avE '^(SLF4J|log4j|WARN|HBase Shell|Use |Version|Took)' | grep -a . | head -12
