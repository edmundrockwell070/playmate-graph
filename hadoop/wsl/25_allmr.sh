#!/usr/bin/env bash
# 依次跑完剩余 MR 阶段，每阶段报告行数
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop
export PATH=$PATH:$HADOOP_HOME/bin:$HADOOP_HOME/sbin

cd /home/lab/playmate || exit 1

for st in mr2 mr3 mr4a mr4b mr4c; do
  echo "════════ $st ════════"
  bash hadoop/run_cluster.sh "$st" > "/tmp/m_$st.log" 2>&1
  rc=$?
  grep -aE '^\s*\[[a-z0-9_]+ *\]' "/tmp/m_$st.log" | tail -4
  if [ $rc -ne 0 ]; then
    echo "  ✗ 失败 rc=$rc"
    grep -aE 'Exception|ERROR|Error:|fail' "/tmp/m_$st.log" | grep -av INFO | head -5
    exit $rc
  fi
  echo "  ✓ 完成"
  echo
done

echo "════════ 汇总 ════════"
bash hadoop/run_cluster.sh summary 2>&1 | grep -aE '^\s*\['
