#!/usr/bin/env bash
echo "=== profile.d 中的 HADOOP_CLASSPATH ==="
if grep -q HADOOP_CLASSPATH /etc/profile.d/hadoop.sh 2>/dev/null; then
  echo "  仍存在："
  grep HADOOP_CLASSPATH /etc/profile.d/hadoop.sh
else
  echo "  已移除"
fi

echo
echo "=== 实际环境变量（模拟 run_cluster.sh 的 shell）==="
echo "  HADOOP_CLASSPATH=${HADOOP_CLASSPATH:-<unset>}"
echo "  JAVA_HOME=$JAVA_HOME"
echo "  HADOOP_HOME=$HADOOP_HOME"

echo
echo "=== hadoop classpath 长度（jar 数量）==="
CP=$(hadoop classpath 2>/dev/null)
echo "  条目数: $(echo "$CP" | tr ':' '\n' | grep -c '\.jar$')"
echo "  总长度: ${#CP} 字符"

echo
echo "=== streaming jar 存在性 ==="
ls -l /home/lab/hadoop-3.3.6/share/hadoop/tools/lib/hadoop-streaming-3.3.6.jar
