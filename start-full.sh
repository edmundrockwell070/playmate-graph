#!/usr/bin/env bash
set -euo pipefail

export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HBASE_HOME=/home/lab/hbase-2.4.18
export DATA_MODE=hbase

echo "Waiting for HBase and its Thrift API..."
for i in $(seq 1 90); do
  if /home/lab/pmgvenv/bin/python -c 'import happybase; c=happybase.Connection(timeout=5000); assert b"kg_node" in c.tables()' >/dev/null 2>&1; then
    cd /home/lab/playmate/backend
    echo "PlayMate Graph: http://localhost:8011"
    exec /home/lab/pmgvenv/bin/uvicorn app:app --host 127.0.0.1 --port 8011
  fi
  sleep 3
done

echo "HBase did not become ready. Check: wsl -d PlayMate-Ubuntu -u root -- systemctl status hbase-master hbase-regionserver hbase-thrift" >&2
exit 1
