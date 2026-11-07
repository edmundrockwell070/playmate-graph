#!/usr/bin/env bash
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HIVE_HOME=/home/lab/apache-hive-3.1.3-bin
export HIVE_CONF_DIR=$HIVE_HOME/conf
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$HIVE_HOME/bin:$PATH

echo "=== 走 YARN（关闭 local.auto）==="
hive --database playmate \
  --hiveconf hive.exec.mode.local.auto=false \
  --hiveconf mapreduce.job.reduces=1 \
  --hiveconf hive.execution.engine=mr \
  -e "SELECT COUNT(*) AS n FROM dwd_games;" > /tmp/h2.log 2>&1

echo "退出码=$?"
grep -aE 'FAILED|OK$|^[0-9]+$|Exception|Caused by|return code' /tmp/h2.log | head -14

echo
echo "=== 若失败，看容器日志 ==="
if grep -qa 'FAILED' /tmp/h2.log; then
  APP=$(grep -aoE 'application_[0-9]+_[0-9]+' /tmp/h2.log | head -1)
  echo "  app=$APP"
  timeout 20 yarn logs -applicationId "$APP" 2>/dev/null | grep -aE 'Error|Exception|Caused by|Container .* is running beyond|OutOfMemory|memory' | head -12
else
  echo "  成功，无需查日志"
fi
