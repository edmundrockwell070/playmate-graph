#!/usr/bin/env bash
# 第 12 步：用 EnvironmentFile 重建 systemd units
#
# 上一个版本失败原因：
#   ExecStart="hdfs --daemon start" 缺少子命令(namenode)，
#   hdfs 把 "--daemon start" 当参数后没拿到子命令，直接打印 usage 退出 1。
#   同时 Environment= 多行传递在 Type=forking 下不够稳，改用 EnvironmentFile。
set -e

HH=/home/lab/hadoop-3.3.6
JH=/usr/lib/jvm/java-8-openjdk-amd64
UNIT=/etc/systemd/system

echo "=== 1. 清理旧进程与旧 unit ==="
systemctl stop hadoop-namenode hadoop-datanode hadoop-secondarynamenode \
              hadoop-resourcemanager hadoop-nodemanager 2>/dev/null || true
for p in NameNode DataNode SecondaryNameNode ResourceManager NodeManager; do
  pkill -9 -f "$p" 2>/dev/null || true
done
sleep 2

# 清掉可能残留的 pid 文件，否则 is_running 判断会误以为已在运行
rm -f /home/lab/hadoop-tmp/pids/*.pid

echo
echo "=== 2. 写 EnvironmentFile ==="
mkdir -p /etc/hadoop-env
cat > /etc/hadoop-env/hadoop.env <<EOF
JAVA_HOME=$JH
HADOOP_HOME=$HH
HADOOP_CONF_DIR=$HH/etc/hadoop
HADOOP_MAPRED_HOME=$HH
HADOOP_COMMON_HOME=$HH
HADOOP_HDFS_HOME=$HH
YARN_HOME=$HH
PATH=/home/lab/.local/bin:/usr/local/bin:/usr/bin:/bin
HADOOP_PID_DIR=/home/lab/hadoop-tmp/pids
HADOOP_LOG_DIR=$HH/logs
TERM=dumb
EOF
chmod 644 /etc/hadoop-env/hadoop.env
echo "  /etc/hadoop-env/hadoop.env"

echo
echo "=== 3. 重建 units（正确子命令）==="
mk() {
  local name=$1 desc=$2 bin=$3 daemon=$4 pidname=$5 after=$6
  cat > "$UNIT/$name.service" <<EOF
[Unit]
Description=$desc
After=network.target${after:+ $after}

[Service]
Type=forking
User=lab
Group=lab
EnvironmentFile=/etc/hadoop-env/hadoop.env
ExecStart=$bin --daemon start $pidname
ExecStop=$bin --daemon stop $pidname
PIDFile=/home/lab/hadoop-tmp/pids/hadoop-lab-$pidname.pid
Restart=no
TimeoutStartSec=90
TimeoutStopSec=60

[Install]
WantedBy=multi-user.target
EOF
  echo "  $name -> $(basename $bin) --daemon start $pidname"
}

mk hadoop-namenode          "Hadoop NameNode"          "$HH/bin/hdfs" x namenode          ""
mk hadoop-datanode          "Hadoop DataNode"          "$HH/bin/hdfs" x datanode          "hadoop-namenode.service"
mk hadoop-secondarynamenode "Hadoop SecondaryNameNode" "$HH/bin/hdfs" x secondarynamenode "hadoop-namenode.service"
mk hadoop-resourcemanager   "Hadoop ResourceManager"   "$HH/bin/yarn" x resourcemanager   ""
mk hadoop-nodemanager       "Hadoop NodeManager"       "$HH/bin/yarn" x nodemanager       "hadoop-resourcemanager.service"

systemctl daemon-reload
echo "  daemon-reload done"

echo
echo "=== 4. 启动 HDFS ==="
systemctl start hadoop-namenode
sleep 12
systemctl start hadoop-datanode hadoop-secondarynamenode
sleep 6

for s in hadoop-namenode hadoop-datanode hadoop-secondarynamenode; do
  printf "  %-30s %s\n" "$s" "$(systemctl is-active $s)"
done

echo
echo "=== 5. jps ==="
jps
