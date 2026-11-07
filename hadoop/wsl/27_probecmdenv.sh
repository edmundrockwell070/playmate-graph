#!/usr/bin/env bash
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop
H=/home/lab/playmate/hadoop
JAR=$HADOOP_HOME/share/hadoop/tools/lib/hadoop-streaming-3.3.6.jar

cd /home/lab/playmate || exit 1
hadoop fs -rm -r -f /playmate/_probe >/dev/null 2>&1

echo "=== 测试：-cmdenv 放在末尾 ==="
hadoop jar "$JAR" \
  -D mapreduce.job.reduces=2 \
  -files "$H/streaming/mr3_assoc/mapper_rules.py,$H/streaming/identity.py,$H/tag_counts.tsv" \
  -mapper "python3 mapper_rules.py" \
  -reducer "python3 identity.py" \
  -input /playmate/cooc \
  -output /playmate/_probe \
  -cmdenv TOTAL_GAMES=3758 2>&1 | grep -aE 'Unrecognized|Streaming Command Failed|Running job|Job .* completed|map [0-9]+%|reduce [0-9]+%|Output directory' | tail -8

echo
echo "=== 结果行数 ==="
hadoop fs -cat '/playmate/_probe/part-*' 2>/dev/null | wc -l
