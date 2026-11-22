#!/usr/bin/env bash
set -euo pipefail

check_ready() {
  timeout 8s /home/lab/pmgvenv/bin/python -c \
    'import happybase; c=happybase.Connection(timeout=5000); assert b"kg_node" in c.tables()' \
    >/dev/null 2>&1
}

wait_ready() {
  for i in $(seq 1 8); do
    if check_ready; then return 0; fi
    sleep 5
  done
  return 1
}

echo "Starting HBase services..."
systemctl start hbase-zookeeper.service hbase-master.service \
  hbase-regionserver.service hbase-thrift.service
if wait_ready; then
  echo "HBase is ready."
  exit 0
fi

echo "Recovering HBase region assignments after WSL shutdown..."
systemctl stop hbase-thrift.service hbase-regionserver.service hbase-master.service
systemctl start hbase-master.service hbase-regionserver.service hbase-thrift.service
if wait_ready; then
  echo "HBase is ready."
  exit 0
fi

echo "HBase did not become ready. Inspect journalctl -u hbase-master.service" >&2
exit 1
