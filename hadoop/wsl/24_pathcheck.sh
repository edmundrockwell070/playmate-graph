#!/usr/bin/env bash
# 诊断 mapper.py 路径问题
echo "=== 当前目录 ==="
pwd
echo
echo "=== 目标文件 ==="
ls -l streaming/mr1_clean/mapper.py 2>&1
echo
echo "=== run_cluster.sh 里的 HERE ==="
cd /home/lab/playmate/hadoop || exit 1
pwd
ls -l streaming/mr1_clean/ 2>&1 | head -5
echo
echo "=== 脚本执行时 cd 到哪 ==="
grep -n '^HERE=\|^cd "\$HERE"' /home/lab/playmate/hadoop/run_cluster.sh
