#!/usr/bin/env bash
# 第 5 步：修复环境变量加载位置
#
# 问题：Ubuntu 的 ~/.bashrc 开头有
#   case $- in *i*) ;; *) return;; esac
# 非交互式 shell 会直接 return，导致后面追加的 export 全部不执行。
# 这就是 `bash -lc "hadoop version"` 报 command not found 的原因。
#
# 解决：写到 /etc/profile.d/，所有 shell（交互/非交互/login）都会加载。
set -e

HV=3.3.6
HH=/home/lab/hadoop-$HV
JH=/usr/lib/jvm/java-8-openjdk-amd64

cat > /etc/profile.d/hadoop.sh <<EOF
# Hadoop 环境变量（playmate-graph 项目）
export JAVA_HOME=$JH
export HADOOP_HOME=$HH
export HADOOP_CONF_DIR=\$HADOOP_HOME/etc/hadoop
export HADOOP_MAPRED_HOME=\$HADOOP_HOME
export HADOOP_COMMON_HOME=\$HADOOP_HOME
export HADOOP_HDFS_HOME=\$HADOOP_HOME
export YARN_HOME=\$HADOOP_HOME
export YARN_CONF_DIR=\$HADOOP_CONF_DIR
export HADOOP_CLASSPATH=\$HADOOP_HOME/share/hadoop/tools/lib/*
export HADOOP_OPTS="-Djava.library.path=\$HADOOP_HOME/lib/native"
export PATH=\$PATH:\$HADOOP_HOME/bin:\$HADOOP_HOME/sbin
EOF
chmod 644 /etc/profile.d/hadoop.sh
echo "已写入 /etc/profile.d/hadoop.sh"

# 同时给 /etc/environment 加一份，覆盖极简非登录场景
if ! grep -q 'HADOOP_HOME' /etc/environment 2>/dev/null; then
  {
    echo "JAVA_HOME=$JH"
    echo "HADOOP_HOME=$HH"
  } >> /etc/environment
  echo "已追加 /etc/environment"
fi

echo
echo "=== 清理 ~/.bashrc 里无效的块（避免混淆）==="
MARK="# >>> hadoop-playmate >>>"
if grep -q "$MARK" /home/lab/.bashrc 2>/dev/null; then
  sed -i "/$MARK/,/# <<< hadoop-playmate <<</d" /home/lab/.bashrc
  echo "  已移除（改由 profile.d 统一提供）"
fi

echo
echo "=== 验证：非交互式 login shell ==="
su - lab -c 'hadoop version 2>&1 | head -3' || echo "  FAILED"
echo
echo "=== 验证：非交互式 non-login shell ==="
su lab -s /bin/bash -c 'hadoop version 2>&1 | head -1' || echo "  FAILED"
