#!/usr/bin/env bash
echo "=== systemd 托管的 Hadoop 服务 ==="
for s in hadoop-namenode hadoop-datanode hadoop-secondarynamenode hadoop-resourcemanager hadoop-nodemanager; do
  echo "  $s: $(systemctl is-active "$s")  (开机自启: $(systemctl is-enabled "$s" 2>/dev/null))"
done
echo
echo "=== HDFS 上的产出 ==="
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop
hadoop fs -ls /playmate 2>/dev/null | awk '{print "  " $8}'
echo
echo "=== YARN 历史作业数 ==="
timeout 20 yarn application -list -appStates ALL 2>/dev/null | tail -3
