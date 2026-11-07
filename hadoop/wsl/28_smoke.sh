#!/usr/bin/env bash
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop
export PATH=$PATH:$HADOOP_HOME/bin:$HADOOP_HOME/sbin
cd /home/lab/playmate || exit 1

echo "════════ smoke 校验 ════════"
bash hadoop/run_cluster.sh smoke 2>&1 | grep -a -E 'MR[0-9]|全部一致|不一致'

echo
echo "════════ 导出到 data/out ════════"
bash hadoop/run_cluster.sh export 2>&1 | grep -a -E 'data/out|完成'

echo
echo "════════ 导出结果 ════════"
ls -la data/out/*.tsv 2>/dev/null | awk '{printf "  %-28s %10s\n", $9, $5}'
