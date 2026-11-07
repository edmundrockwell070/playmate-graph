#!/usr/bin/env bash
export HBASE_HOME=/home/lab/hbase-2.4.18

echo "=== Master 进程是否存活 ==="
jps | grep -E 'HMaster|HRegionServer|HQuorumPeer' || echo "  无 HBase 进程"

echo
echo "=== Master 日志中的 ERROR / FATAL ==="
grep -aE 'ERROR|FATAL|Exception|Aborting|Shutdown' "$HBASE_HOME/logs"/hbase-lab-master-Rockwell.log 2>/dev/null | grep -av 'SLF4J' | tail -15 | sed 's/^/  /'

echo
echo "=== 日志最后 25 行 ==="
tail -25 "$HBASE_HOME/logs"/hbase-lab-master-Rockwell.log 2>/dev/null | sed 's/^/  /'

echo
echo "=== .out 文件 ==="
tail -15 "$HBASE_HOME/logs"/hbase-lab-master-Rockwell.out 2>/dev/null | sed 's/^/  /'
