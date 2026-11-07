#!/usr/bin/env bash
# 第 11 步：用 systemd 托管 Hadoop 守护进程
#
# 为什么必须这么做：
#   1. yarn-daemon.sh / hdfs --daemon 启动的进程挂在当前会话下。
#      一旦 wsl.exe 客户端结束（或被 kill），整个进程树被连带杀干净，
#      表现为"RM 刚起来就没了"、"YARN 时好时坏"。
#   2. systemd 已启用，托管后：脱离会话、可 systemctl 管理、可开机自启。
#
# 同时移除 HADOOP_CLASSPATH=.../* 通配符：
#   它会让 `hadoop classpath` 展开成上百个 jar，污染容器 classpath，
#   并且是 `hadoop jar` 解析主类错位（ClassNotFoundException: -D）的根因。
set -e

HH=/home/lab/hadoop-3.3.6
JH=/usr/lib/jvm/java-8-openjdk-amd64
UNIT=/etc/systemd/system

echo "=== 1. 移除有害的 HADOOP_CLASSPATH ==="
if grep -q 'HADOOP_CLASSPATH' /etc/profile.d/hadoop.sh 2>/dev/null; then
  sed -i '/HADOOP_CLASSPATH/d' /etc/profile.d/hadoop.sh
  echo "  已移除通配符 HADOOP_CLASSPATH"
fi

echo
echo "=== 2. 清理所有旧进程 ==="
for p in NameNode DataNode SecondaryNameNode ResourceManager NodeManager; do
  pkill -9 -f "$p" 2>/dev/null && echo "  killed $p" || true
done
sleep 2

echo
echo "=== 3. 生成 systemd unit ==="

mk_unit() {
  local name=$1 desc=$2 user=$3 cmd=$4 pid=$5 after=$6
  cat > "$UNIT/$name.service" <<EOF
[Unit]
Description=$desc
After=network.target${after:+ $after}

[Service]
Type=forking
User=$user
Group=$user
Environment=JAVA_HOME=$JH
Environment=HADOOP_HOME=$HH
Environment=HADOOP_CONF_DIR=$HH/etc/hadoop
Environment=HADOOP_MAPRED_HOME=$HH
Environment=YARN_CONF_DIR=$HH/etc/hadoop
Environment=PATH=/home/lab/.local/bin:/usr/local/bin:/usr/bin:/bin
Environment=HADOOP_PID_DIR=/home/lab/hadoop-tmp/pids
Environment=HADOOP_LOG_DIR=$HH/logs
ExecStart=$cmd start
ExecStop=$cmd stop
PIDFile=/home/lab/hadoop-tmp/pids/hadoop-lab-$pid.pid
Restart=on-failure
RestartSec=8
TimeoutStopSec=60

[Install]
WantedBy=multi-user.target
EOF
  echo "  $name.service"
}

mkdir -p /home/lab/hadoop-tmp/pids
chown lab:lab /home/lab/hadoop-tmp/pids

mk_unit hadoop-namenode        "Hadoop NameNode"        lab "$HH/bin/hdfs --daemon"  namenode        ""
mk_unit hadoop-datanode        "Hadoop DataNode"        lab "$HH/bin/hdfs --daemon"  datanode        "hadoop-namenode.service"
mk_unit hadoop-secondarynamenode "Hadoop SecondaryNameNode" lab "$HH/bin/hdfs --daemon" secondarynamenode "hadoop-namenode.service"
mk_unit hadoop-resourcemanager "Hadoop ResourceManager" lab "$HH/bin/yarn --daemon"  resourcemanager ""
mk_unit hadoop-nodemanager     "Hadoop NodeManager"     lab "$HH/bin/yarn --daemon"  nodemanager     "hadoop-resourcemanager.service"

echo
echo "=== 4. 重新加载 systemd ==="
systemctl daemon-reload
echo "  done"

echo
echo "=== 5. 启用开机自启 ==="
for s in hadoop-namenode hadoop-datanode hadoop-secondarynamenode hadoop-resourcemanager hadoop-nodemanager; do
  systemctl enable "$s" 2>&1 | tail -1
done
