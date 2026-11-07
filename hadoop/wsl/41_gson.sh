#!/usr/bin/env bash
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$PATH

echo "=== 本地仓库是否已有 gson ==="
find "$HADOOP_HOME" -name 'gson*.jar' 2>/dev/null | head -5
echo
echo "=== maven 本地仓库 ==="
ls ~/.m2/repository/com/google/code/gson/gson/ 2>/dev/null || echo "  无"
echo
echo "=== 项目 lib ==="
ls -l /home/lab/playmate/hadoop/java/lib/ 2>/dev/null || echo "  无 lib 目录"
echo
echo "=== javac ==="
javac -version 2>&1
echo
echo "=== 尝试下载 gson ==="
mkdir -p /home/lab/playmate/hadoop/java/lib
cd /home/lab/playmate/hadoop/java/lib || exit 1
if [ -f gson-2.10.1.jar ]; then
  echo "  已存在"
else
  curl -fsSL --max-time 90 -o gson-2.10.1.jar \
    https://repo1.maven.org/maven2/com/google/code/gson/gson/2.10.1/gson-2.10.1.jar \
    && echo "  下载成功" || echo "  下载失败"
fi
ls -l gson-2.10.1.jar 2>/dev/null
