#!/usr/bin/env bash
# 运行一个 MR 阶段，只输出关键信息
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop
export PATH=$PATH:$HADOOP_HOME/bin:$HADOOP_HOME/sbin

cd /home/lab/playmate || exit 1

STAGE="${1:-mr1}"
LOG="/tmp/mr_out_${STAGE}.log"

bash hadoop/run_cluster.sh "$STAGE" > "$LOG" 2>&1
RC=$?

echo "=== $STAGE 退出码=$RC ==="
echo
echo "--- 关键行 ---"
grep -E '\[mr|\[upload|\[env\]|行|Safe mode|ERROR|Exception|FAILED|Traceback' "$LOG" \
  | grep -v 'INFO' | head -30
echo
echo "--- 尾部 ---"
tail -6 "$LOG"
exit "$RC"
