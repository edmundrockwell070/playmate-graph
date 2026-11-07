#!/usr/bin/env bash
echo "=== WSL 状态 ==="
free -g | head -2
echo
echo "=== 磁盘 ==="
df -h / | tail -1
echo
echo "=== Hadoop 服务 ==="
for s in hadoop-namenode hadoop-datanode hadoop-secondarynamenode hadoop-resourcemanager hadoop-nodemanager; do
  echo "  $s: $(systemctl is-active $s 2>/dev/null)"
done
echo
echo "=== 后端 ==="
curl -s --max-time 3 http://127.0.0.1:8000/api/health || echo "  未运行"
echo
echo "=== 已装组件 ==="
for c in hadoop hive hbase spark-submit mvn python3; do
  p=$(command -v $c 2>/dev/null)
  echo "  $c: ${p:-未安装}"
done
echo
echo "=== Java 版本列表 ==="
ls /usr/lib/jvm/ 2>/dev/null
