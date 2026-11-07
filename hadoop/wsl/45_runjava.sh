#!/usr/bin/env bash
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$PATH

cd /home/lab/playmate || exit 1

echo "════════ Java 原生 MapReduce ════════"
bash hadoop/run_cluster.sh java > /tmp/java_mr.log 2>&1
rc=$?
echo "退出码=$rc"

echo
echo "--- 阶段与行数 ---"
grep -a -E '^\[java\]|^\[1;36m\[[0-9:]+\] J[0-9]|^  \[' /tmp/java_mr.log | sed 's/\x1b\[[0-9;]*m//g'

echo
echo "--- 错误（若有）---"
grep -a -E 'Exception|ERROR|Error:|FAILED|Streaming Command Failed' /tmp/java_mr.log | grep -a -v 'INFO' | head -12 || echo "  无"

echo
echo "--- 作业列表 ---"
timeout 25 yarn application -list -appStates ALL 2>/dev/null | grep -a -E 'Job[1-4]|Total' | tail -8
