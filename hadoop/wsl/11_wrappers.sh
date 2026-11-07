#!/usr/bin/env bash
# 第 10 步：用包装脚本替换软链
#
# 软链 /usr/local/bin/yarn -> $HADOOP_HOME/bin/yarn 会失效：
#   bin/yarn 内部按 $0 推导 HADOOP_HOME（$0/../../），
#   软链后 $0=/usr/local/bin/yarn，推出 /usr/local/libexec，找不到 yarn-config.sh。
# 改为 wrapper：显式 cd 到真实 bin 目录再调用，$0 就正确了。
set -e

HH=/home/lab/hadoop-3.3.6

echo "=== 删除旧软链 ==="
for c in hadoop hdfs yarn mapred; do
  if [ -L "/usr/local/bin/$c" ]; then rm -f "/usr/local/bin/$c"; echo "  rm $c"; fi
done

echo
echo "=== 写包装脚本 ==="
for c in hadoop hdfs yarn mapred; do
  cat > "/usr/local/bin/$c" <<EOF
#!/usr/bin/env bash
export JAVA_HOME=\${JAVA_HOME:-/usr/lib/jvm/java-8-openjdk-amd64}
export HADOOP_HOME=\${HADOOP_HOME:-$HH}
export HADOOP_CONF_DIR=\${HADOOP_CONF_DIR:-\$HADOOP_HOME/etc/hadoop}
cd "\$HADOOP_HOME/bin" || exit 1
exec ./$c "\$@"
EOF
  chmod +x "/usr/local/bin/$c"
  echo "  /usr/local/bin/$c"
done

for c in start-dfs.sh stop-dfs.sh start-yarn.sh stop-yarn.sh start-all.sh stop-all.sh; do
  [ -f "$HH/sbin/$c" ] || continue
  cat > "/usr/local/bin/$c" <<EOF
#!/usr/bin/env bash
export JAVA_HOME=\${JAVA_HOME:-/usr/lib/jvm/java-8-openjdk-amd64}
export HADOOP_HOME=\${HADOOP_HOME:-$HH}
export HADOOP_CONF_DIR=\${HADOOP_CONF_DIR:-\$HADOOP_HOME/etc/hadoop}
cd "\$HADOOP_HOME/sbin" || exit 1
exec ./$c "\$@"
EOF
  chmod +x "/usr/local/bin/$c"
  echo "  /usr/local/bin/$c"
done

# 移除会坑人的 YARN_CONF_DIR（新版已弃用，有它才有 WARNING）
if grep -q 'YARN_CONF_DIR' /etc/profile.d/hadoop.sh 2>/dev/null; then
  sed -i '/export YARN_CONF_DIR=/d' /etc/profile.d/hadoop.sh
  echo
  echo "  已移除 YARN_CONF_DIR（Hadoop 3.x 用 HADOOP_CONF_DIR）"
fi

echo
echo "=== 验证 ==="
echo -n "  yarn node -list : "
timeout 40 yarn node -list 2>&1 | grep -E 'RUNNING|Total Nodes' | head -2
echo -n "  hadoop version  : "; hadoop version 2>&1 | head -1
echo -n "  hdfs 命令       : "; hdfs version 2>&1 | head -1
