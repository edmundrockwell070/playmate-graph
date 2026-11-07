#!/usr/bin/env bash
# 第 4 步：部署 Hadoop 配置 + 环境变量 + 格式化 HDFS
set -e

HV=3.3.6
HH=/home/lab/hadoop-$HV
CONF_SRC=/mnt/c/Users/32137/Desktop/产品开发实践/_wslsetup/conf

echo "=== 1. 复制配置文件 ==="
for f in core-site.xml hdfs-site.xml yarn-site.xml mapred-site.xml; do
  cp "$CONF_SRC/$f" "$HH/etc/hadoop/$f"
  echo "  -> $f"
done

echo
echo "=== 2. 确保 JAVA_HOME 写入 hadoop-env.sh ==="
# Ubuntu 的 openjdk-8 路径是 /usr/lib/jvm/java-8-openjdk-amd64
JH=$(readlink -f /usr/lib/jvm/java-8-openjdk-amd64)
echo "  JAVA_HOME=$JH"
if grep -q '^export JAVA_HOME=' "$HH/etc/hadoop/hadoop-env.sh"; then
  sed -i "s|^export JAVA_HOME=.*|export JAVA_HOME=$JH|" "$HH/etc/hadoop/hadoop-env.sh"
else
  echo "export JAVA_HOME=$JH" >> "$HH/etc/hadoop/hadoop-env.sh"
fi
grep '^export JAVA_HOME=' "$HH/etc/hadoop/hadoop-env.sh"

echo
echo "=== 3. 写入 ~/.bashrc 环境变量 ==="
MARK="# >>> hadoop-playmate >>>"
if grep -q "$MARK" /home/lab/.bashrc 2>/dev/null; then
  echo "  已存在，先移除旧块"
  sed -i "/$MARK/,/# <<< hadoop-playmate <<</d" /home/lab/.bashrc
fi
cat >> /home/lab/.bashrc <<EOF
$MARK
export JAVA_HOME=$JH
export HADOOP_HOME=$HH
export HADOOP_CONF_DIR=\$HADOOP_HOME/etc/hadoop
export HADOOP_MAPRED_HOME=\$HADOOP_HOME
export HADOOP_COMMON_HOME=\$HADOOP_HOME
export HADOOP_HDFS_HOME=\$HADOOP_HOME
export YARN_HOME=\$HADOOP_HOME
export PATH=\$PATH:\$HADOOP_HOME/bin:\$HADOOP_HOME/sbin
export HADOOP_OPTS="-Djava.library.path=\$HADOOP_HOME/lib/native"
export YARN_CONF_DIR=\$HADOOP_CONF_DIR
export HADOOP_CLASSPATH=\$HADOOP_HOME/share/hadoop/tools/lib/*
# <<< hadoop-playmate <<<
EOF
echo "  已写入 ~/.bashrc"

echo
echo "=== 4. 建临时目录（LF 权限）==="
mkdir -p /home/lab/hadoop-tmp/dfs/name /home/lab/hadoop-tmp/dfs/data
chown -R lab:lab /home/lab/hadoop-tmp

echo
echo "=== 5. 格式化 HDFS（仅首次）==="
if [ -d /home/lab/hadoop-tmp/dfs/name/current ]; then
  echo "  已格式化过，跳过（如需重来：rm -rf /home/lab/hadoop-tmp）"
else
  su - lab -c "export JAVA_HOME=$JH; $HH/bin/hdfs namenode -format -force -nonInteractive" 2>&1 | tail -8
fi

echo
echo "=== 6. 验证 hadoop 命令 ==="
su - lab -c "hadoop version 2>&1 | head -3"
