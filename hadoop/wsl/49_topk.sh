#!/usr/bin/env bash
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$PATH

echo "=== j_topk 目录 ==="
hadoop fs -ls /playmate/j_topk 2>&1 | head -6

echo
echo "=== j_sim 前 3 行（TopK 输入格式）==="
hadoop fs -cat '/playmate/j_sim/part-*' 2>/dev/null | head -3

echo
echo "=== j_topk 内容 ==="
hadoop fs -cat '/playmate/j_topk/part-*' 2>/dev/null | head -3
echo "行数: $(hadoop fs -cat '/playmate/j_topk/part-*' 2>/dev/null | wc -l)"

echo
echo "=== 对比：Streaming 版 sim 前 3 行 ==="
hadoop fs -cat '/playmate/sim/part-*' 2>/dev/null | head -3

echo
echo "=== 对比：Streaming 版 topk 前 3 行 ==="
hadoop fs -cat '/playmate/topk/part-*' 2>/dev/null | head -3
