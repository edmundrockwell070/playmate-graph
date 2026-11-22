#!/usr/bin/env bash
set -euo pipefail

HB=/home/lab/hbase-2.4.18
cat > /usr/local/bin/pmg-wait-port <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
for i in $(seq 1 150); do
  if ss -ltn | grep -q ":$1 "; then exit 0; fi
  sleep 1
done
echo "Port $1 was not ready after 150 seconds" >&2
exit 1
EOF
chmod 755 /usr/local/bin/pmg-wait-port

for spec in 'zookeeper:ZooKeeper:' 'master:HBase Master:hbase-zookeeper.service' 'regionserver:HBase RegionServer:hbase-master.service' 'thrift:HBase Thrift:hbase-regionserver.service'; do
  IFS=: read -r role label dependency <<< "$spec"
  wait_port=""
  case "$role" in
    master) wait_port=2181 ;;
    regionserver) wait_port=16000 ;;
    thrift) wait_port=16020 ;;
  esac
  if [ "$role" = thrift ]; then
    command_line="$HB/bin/hbase thrift start -p 9090"
  else
    command_line="$HB/bin/hbase $role"
    if [ "$role" != zookeeper ]; then command_line="$command_line start"; fi
  fi
  cat > "/etc/systemd/system/hbase-$role.service" <<EOF
[Unit]
Description=$label
After=hadoop-namenode.service $dependency
Requires=hadoop-namenode.service $dependency

[Service]
Type=simple
User=lab
Group=lab
Environment=JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
Environment=HADOOP_HOME=/home/lab/hadoop-3.3.6
Environment=HBASE_HOME=$HB
$(if [ -n "$wait_port" ]; then echo "ExecStartPre=/usr/local/bin/pmg-wait-port $wait_port"; fi)
ExecStart=$command_line
Restart=on-failure
RestartSec=8
TimeoutStartSec=180
LimitNOFILE=10240

[Install]
WantedBy=multi-user.target
EOF
done
systemctl daemon-reload
systemctl enable hbase-zookeeper.service hbase-master.service hbase-regionserver.service hbase-thrift.service
systemctl start hbase-zookeeper.service
for i in $(seq 1 120); do
  if ss -ltn | grep -q ':2181 '; then break; fi
  sleep 1
done
systemctl start hbase-master.service
