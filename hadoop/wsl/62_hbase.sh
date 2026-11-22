#!/usr/bin/env bash
# 安装 HBase 2.4.18（与 Hadoop 3.3.6 兼容）
set -e

export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6

VER=2.4.18
TAR=hbase-$VER-bin.tar.gz
URL="https://mirrors.huaweicloud.com/apache/hbase/$VER/$TAR"
DEST=/home/lab
HB="$DEST/hbase-$VER"

echo "=== 1. 下载（华为云）==="
cd /tmp || exit 1
if [ -d "$HB" ]; then
  echo "  已存在，跳过"
else
  rm -f "$TAR"
  curl -fL --max-time 900 --retry 2 -o "$TAR" "$URL"
  ls -lh "$TAR"
  echo "=== 2. 解压 ==="
  tar -xzf "$TAR" -C "$DEST"
  chown -R lab:lab "$HB"
fi

echo
echo "=== 3. 配置 hbase-site.xml（伪分布式，存 HDFS）==="
cat > "$HB/conf/hbase-site.xml" <<'XML'
<?xml version="1.0"?>
<?xml-stylesheet type="text/xsl" href="configuration.xsl"?>
<configuration>
  <property>
    <name>hbase.rootdir</name>
    <value>hdfs://localhost:9000/hbase</value>
  </property>
  <property>
    <name>hbase.cluster.distributed</name>
    <value>true</value>
  </property>
  <property>
    <name>hbase.tmp.dir</name>
    <value>/home/lab/hbase-tmp</value>
  </property>
  <property>
    <name>hbase.zookeeper.property.dataDir</name>
    <value>/home/lab/hbase-zk</value>
  </property>
  <property>
    <name>hbase.zookeeper.quorum</name>
    <value>localhost</value>
  </property>
  <property>
    <name>hbase.wal.provider</name>
    <value>filesystem</value>
  </property>
  <property>
    <name>hbase.wal.meta_provider</name>
    <value>filesystem</value>
  </property>
  <property>
    <name>hbase.master.info.port</name>
    <value>16010</value>
  </property>
  <property>
    <name>hbase.regionserver.info.port</name>
    <value>16030</value>
  </property>
  <!-- 内存收紧到 1GB，WSL 只有 7.6GB -->
  <property>
    <name>hbase.regionserver.global.memstore.size</name>
    <value>0.3</value>
  </property>
  <property>
    <name>hfile.block.cache.size</name>
    <value>0.3</value>
  </property>
  <property>
    <name>hbase.hregion.memstore.flush.size</name>
    <value>33554432</value>
  </property>
</configuration>
XML

echo
echo "=== 4. hbase-env.sh ==="
cat > "$HB/conf/hbase-env.sh" <<EOF
export JAVA_HOME=$JAVA_HOME
export HBASE_MANAGES_ZK=true
export HBASE_HEAPSIZE=1024
export HBASE_MASTER_OPTS="-Xmx768m -Xms512m"
export HBASE_REGIONSERVER_OPTS="-Xmx1024m -Xms512m"
export HBASE_LOG_DIR=$HB/logs
EOF

mkdir -p /home/lab/hbase-tmp /home/lab/hbase-zk "$HB/logs"
chown -R lab:lab /home/lab/hbase-tmp /home/lab/hbase-zk "$HB"

echo
echo "=== 5. 环境变量 + 包装脚本 ==="
cat > /etc/profile.d/hbase.sh <<EOF
export HBASE_HOME=$HB
export PATH=\$PATH:\$HBASE_HOME/bin
EOF
chmod 644 /etc/profile.d/hbase.sh

for c in hbase hbase-daemon.sh hbase-shell; do
  [ -f "$HB/bin/$c" ] || continue
  cat > "/usr/local/bin/$c" <<EOF
#!/bin/bash
export JAVA_HOME=$JAVA_HOME
export HADOOP_HOME=$HADOOP_HOME
export HBASE_HOME=$HB
exec $HB/bin/$c "\$@"
EOF
  chmod 755 "/usr/local/bin/$c"
done

echo
echo "=== 6. 版本 ==="
su lab -c "export JAVA_HOME=$JAVA_HOME HBASE_HOME=$HB HADOOP_HOME=$HADOOP_HOME; $HB/bin/hbase version" 2>&1 | grep -aE 'HBase|java version' | head -4
