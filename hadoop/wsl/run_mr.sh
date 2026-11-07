#!/usr/bin/env bash
# 包装脚本：跑指定 MR 阶段，输出精简日志
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop
export PATH=$PATH:$HADOOP_HOME/bin:$HADOOP_HOME/sbin

cd /home/lab/playmate || exit 1
STAGE="${1:-mr1}"
LOG="/tmp/mr_${STAGE}.log"

echo "=== 运行 $STAGE ==="
bash "hadoop/run_cluster.sh" "$STAGE" > "$LOG" 2>&1
RC=$?
echo "退出码: $RC"

echo "--- 关键输出 ---
"
grep -E '行|ERROR|FAILED|Exception|\[mr|\[upload|安全|Traceback|Error:' "$LOG" | grep -vE 'INFO|WARNING' | head -40

echo "
--- 最后 10 行 ---"
tail -10 "$LOG"
exit $RC
