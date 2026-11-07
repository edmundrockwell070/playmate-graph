#!/usr/bin/env bash
# 修 HBase Master 启动失败：
#   报错 "object is not an instance of declaring class"
#   原因：HBase 通过 HBASE_CLASSPATH 继承 Hadoop 全部 jar，
#        hadoop-3.3.6 的依赖（protobuf/jackson/netty）与 HBase 2.4.18 自带版本冲突，
#        org.apache.hadoop.hbase.util.ClassLoaderUtils 反射调用签名对不上。
#   解法：显式关闭 Hadoop classpath 自动探测，只依赖 HBase 自带依赖。
set -e

export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
HB=/home/lab/hbase-2.4.18

echo "=== 1. 停 HBase ==="
pkill -9 -f HMaster 2>/dev/null || true
pkill -9 -f HRegionServer 2>/dev/null || true
pkill -9 -f HQuorumPeer 2>/dev/null || true
sleep 2
hadoop fs -rm -r -f /hbase >/dev/null 2>&1 || true

echo "=== 2. 重写 hbase-env.sh ==="
cat > "$HB/conf/hbase-env.sh" <<EOF
export JAVA_HOME=$JAVA_HOME
export HBASE_MANAGES_ZK=true

# 关键：不继承 Hadoop 的 classpath
export HBASE_DISABLE_HADOOP_CLASSPATH_LOOKUP=true
export HADOOP_HOME=$HADOOP_HOME

# 内存（WSL 7.6GB，控制在 2GB 内）
export HBASE_HEAPSIZE=1024
export HBASE_MASTER_OPTS="-Xmx768m -Xms512m -XX:+UseG1GC"
export HBASE_REGIONSERVER_OPTS="-Xmx1024m -Xms512m -XX:+UseG1GC"

export HBASE_LOG_DIR=$HB/logs
export HBASE_PID_DIR=/home/lab/hadoop-tmp/pids
EOF

chown lab:lab "$HB/conf/hbase-env.sh"
mkdir -p /home/lab/hadoop-tmp/pids
chown lab:lab /home/lab/hadoop-tmp/pids

echo "=== 3. hbase-site.xml 精简（去掉可能冲突的项）==="
cat > "$HB/conf/hbase-site.xml" <<'XML'
<?xml version="1.0"?>
<?xml-stylesheet type="text/xsl" href="configuration.xsl"?>
<configuration>
  <property><name>hbase.rootdir</name><value>hdfs://localhost:9000/hbase</value></property>
  <property><name>hbase.cluster.distributed</name><value>true</value></property>
  <property><name>hbase.tmp.dir</name><value>/home/lab/hbase-tmp</value></property>
  <property><name>hbase.zookeeper.property.dataDir</name><value>/home/lab/hbase-zk</value></property>
  <property><name>hbase.zookeeper.quorum</name><value>localhost</value></property>
  <property><name>hbase.master.info.port</name><value>16010</value></property>
  <property><name>hbase.regionserver.info.port</name><value>16030</value></property>
  <property><name>hbase.unsafe.stream.capability.enforce</name><value>false</value></property>
  <property><name>hbase.wal.provider</name><value>filesystem</value></property>
  <property><name>hbase.regionserver.global.memstore.size</name><value>0.3</value></property>
  <property><name>hfile.block.cache.size</name><value>0.3</value></property>
  <property><name>hbase.hregion.memstore.flush.size</name><value>33554432</value></property>
  <property><name>zookeeper.session.timeout</name><value>90000</value></property>
</configuration>
XML
chown lab:lab "$HB/conf/hbase-site.xml"

echo "=== 4. 启动 ==="
su lab -c "export JAVA_HOME=$JAVA_HOME HADOOP_HOME=$HADOOP_HOME HBASE_HOME=$HB; $HB/bin/start-hbase.sh" 2>&1 | grep -avE 'SLF4J' | tail -5

echo
echo "=== 5. 等 Master 就绪 ==="
for i in $(seq 1 36); do
  sleep 5
  if jps | grep -q HMaster; then
    P=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 http://127.0.0.1:16010/ 2>/dev/null)
    if [ "$P" = "200" ]; then echo "  Master 200 OK（$((i*5))s）"; break; fi
  fi
done

echo
echo "=== 6. 进程 ==="
jps | grep -E 'HMaster|HRegionServer|HQuorumPeer' | sed 's/^/  /'

echo
echo "=== 7. status ==="
echo "status" | timeout 40 "$HB/bin/hbase" shell 2>&1 \
  | grep -avE '^(SLF4J|log4j|WARN|HBase Shell|Use |Version|Took|For )' | grep -a . | head -10
