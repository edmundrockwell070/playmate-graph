#!/usr/bin/env bash
# 同步 run_cluster.sh 到 WSL project
SRC=/mnt/c/Users/32137/Desktop/产品开发实践/playmate-graph/hadoop/run_cluster.sh
DST=/home/lab/playmate/hadoop/run_cluster.sh
cp "$SRC" "$DST"
sed -i 's/\r$//' "$DST"
chown lab:lab "$DST"
chmod +x "$DST"

echo "同步完成: $(wc -l < "$DST") 行"
echo "--- 关键函数检查 ---"
grep -n 'run_streaming()\|fix_yarn()\|fix-yarn)\|timeout 20 yarn' "$DST"
echo
echo "--- bash 语法检查 ---"
bash -n "$DST" && echo "语法 OK"
