#!/usr/bin/env bash
# 安装 Hive 3.1.3（与 Hadoop 3.3.6 兼容，用 MySQL 替代会麻烦，这里用 Derby 内嵌）
set -e

export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop

VER=3.1.3
MIRROR=https://archive.apache.org/dist/hive/hive-$VER
TAR=apache-hive-$VER-bin.tar.gz
DEST=/home/lab

echo "=== 1. 检查是否已装 ==="
if [ -d "$DEST/apache-hive-$VER-bin" ]; then
  echo "  已存在，跳过下载"
else
  echo "=== 2. 下载 Hive $VER ==="
  cd /tmp || exit 1
  if [ ! -f "$TAR" ]; then
    curl -fL --max-time 900 -o "$TAR" "$MIRROR/$TAR" || {
      echo "  官方源失败，换清华镜像"
      curl -fL --max-time 900 -o "$TAR" \
        "https://mirrors.tuna.tsinghua.edu.cn/apache/hive/hive-$VER/$TAR" || exit 1
    }
  fi
  ls -lh "$TAR"

  echo "=== 3. 解压 ==="
  tar -xzf "$TAR" -C "$DEST"
  chown -R lab:lab "$DEST/apache-hive-$VER-bin"
fi

HH="$DEST/apache-hive-$VER-bin"

echo
echo "=== 4. 修 guava 版本冲突（Hive 自带的 guava 比 Hadoop 旧）==="
rm -f "$HH/lib/guava-"*.jar
cp "$HADOOP_HOME/share/hadoop/common/lib/guava-"*.jar "$HH/lib/" 2>/dev/null || true
ls "$HH/lib/" | grep guava | sed 's/^/  /'

echo
echo "=== 5. 写 hive-site.xml ==="
cat > "$HH/conf/hive-site.xml" <<'XML'
<?xml version="1.0" encoding="UTF-8"?>
<?xml-stylesheet type="text/xsl" href="configuration.xsl"?>
<configuration>
  <!-- 元数据存本地 Derby（单机演示够用，免装 MySQL） -->
  <property>
    <name>javax.jdo.option.ConnectionURL</name>
    <value>jdbc:derby:;databaseName=/home/lab/hive-metastore/metastore_db;create=true</value>
  </property>
  <property>
    <name>javax.jdo.option.ConnectionDriverName</name>
    <value>org.apache.derby.jdbc.EmbeddedDriver</value>
  </property>
  <property>
    <name>hive.metastore.warehouse.dir</name>
    <value>/user/hive/warehouse</value>
  </property>
  <property>
    <name>hive.metastore.schema.verification</name>
    <value>false</value>
  </property>

  <!-- 让 Hive 用 YARN 跑 MR，而不是本地模式 -->
  <property>
    <name>mapreduce.framework.name</name>
    <value>yarn</value>
  </property>
  <property>
    <name>yarn.resourcemanager.address</name>
    <value>localhost:8032</value>
  </property>
  <property>
    <name>hive.exec.mode.local.auto</name>
    <value>false</value>
  </property>

  <!-- 关掉 Hive 2+ 的严格模式，方便演示 -->
  <property>
    <name>hive.strict.managed.tables</name>
    <value>false</value>
  </property>

  <!-- 日志目录 -->
  <property>
    <name>hive.querylog.location</name>
    <value>/home/lab/hive-logs</value>
  </property>
</configuration>
XML

echo
echo "=== 6. 建目录 ==="
mkdir -p /home/lab/hive-metastore /home/lab/hive-logs
chown -R lab:lab /home/lab/hive-metastore /home/lab/hive-logs

echo
echo "=== 7. 写环境变量 ==="
cat > /etc/profile.d/hive.sh <<EOF
export HIVE_HOME=$HH
export HIVE_CONF_DIR=$HH/conf
export PATH=\$PATH:\$HIVE_HOME/bin
EOF
chmod 644 /etc/profile.d/hive.sh

# /usr/local/bin 包装脚本（不用软链，软链会破坏 \$0 推导）
for c in hive beeline; do
  cat > /usr/local/bin/$c <<EOF
#!/bin/bash
export JAVA_HOME=$JAVA_HOME
export HADOOP_HOME=$HADOOP_HOME
export HIVE_HOME=$HH
exec $HH/bin/$c "\$@"
EOF
  chmod 755 /usr/local/bin/$c
done

echo
echo "=== 8. 验证 ==="
su lab -c "export JAVA_HOME=$JAVA_HOME HADOOP_HOME=$HADOOP_HOME HIVE_HOME=$HH; $HH/bin/hive --version 2>&1 | head -3"
