#!/usr/bin/env bash
# 安装 Hive 3.1.3 —— 用华为云镜像（实测 14.7 MB/s）
set -e

export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6

VER=3.1.3
TAR=apache-hive-$VER-bin.tar.gz
URL="https://mirrors.huaweicloud.com/apache/hive/hive-$VER/$TAR"
DEST=/home/lab
HH="$DEST/apache-hive-$VER-bin"

echo "=== 1. 下载（华为云）==="
cd /tmp || exit 1
rm -f "$TAR"
curl -fL --max-time 900 --retry 2 -o "$TAR" "$URL"
ls -lh "$TAR"

echo
echo "=== 2. 解压 ==="
rm -rf "$HH"
tar -xzf "$TAR" -C "$DEST"
chown -R lab:lab "$HH"
echo "  解压到 $HH"

echo
echo "=== 3. 修 guava 冲突（Hive 自带 guava 19，Hadoop 用 27）==="
rm -f "$HH"/lib/guava-*.jar
cp "$HADOOP_HOME"/share/hadoop/common/lib/guava-*.jar "$HH/lib/" 2>/dev/null || true
ls "$HH/lib/" | grep -i guava | sed 's/^/  /'

echo
echo "=== 4. hive-site.xml ==="
mkdir -p /home/lab/hive-metastore /home/lab/hive-logs
cat > "$HH/conf/hive-site.xml" <<'XML'
<?xml version="1.0" encoding="UTF-8"?>
<?xml-stylesheet type="text/xsl" href="configuration.xsl"?>
<configuration>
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
  <property>
    <name>datanucleus.schema.autoCreateAll</name>
    <value>true</value>
  </property>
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
    <value>true</value>
  </property>
  <property>
    <name>hive.querylog.location</name>
    <value>/home/lab/hive-logs</value>
  </property>
  <property>
    <name>hive.server2.thrift.port</name>
    <value>10000</value>
  </property>
</configuration>
XML
chown -R lab:lab /home/lab/hive-metastore /home/lab/hive-logs

echo
echo "=== 5. 环境变量 + 包装脚本 ==="
cat > /etc/profile.d/hive.sh <<EOF
export HIVE_HOME=$HH
export HIVE_CONF_DIR=$HH/conf
export PATH=\$PATH:\$HIVE_HOME/bin
EOF
chmod 644 /etc/profile.d/hive.sh

for c in hive beeline schematool; do
  if [ -f "$HH/bin/$c" ]; then
    cat > "/usr/local/bin/$c" <<EOF
#!/bin/bash
export JAVA_HOME=$JAVA_HOME
export HADOOP_HOME=$HADOOP_HOME
export HIVE_HOME=$HH
export HIVE_CONF_DIR=$HH/conf
exec $HH/bin/$c "\$@"
EOF
    chmod 755 "/usr/local/bin/$c"
  fi
done

echo
echo "=== 6. 初始化 metastore schema ==="
su lab -c "export JAVA_HOME=$JAVA_HOME HADOOP_HOME=$HADOOP_HOME HIVE_HOME=$HH; $HH/bin/schematool -dbType derby -initSchema" 2>&1 | tail -8

echo
echo "=== 7. 版本验证 ==="
su lab -c "export JAVA_HOME=$JAVA_HOME HADOOP_HOME=$HADOOP_HOME HIVE_HOME=$HH; $HH/bin/hive --version" 2>&1 | head -4
