#!/usr/bin/env bash
# 同步项目到 WSL 并修正权限
SRC=/mnt/c/Users/32137/Desktop/产品开发实践/playmate-graph
DST=/home/lab/playmate

rsync -a --delete \
  --exclude='__pycache__' --exclude='*.pyc' --exclude='.git' \
  --exclude='data/out' --exclude='hadoop/java/build' --exclude='hadoop/java/target' \
  --exclude='hadoop/java/lib' --exclude='*.venv' --exclude='venv' \
  "$SRC/" "$DST/"

find "$DST" -name '*.sh' -exec sed -i 's/\r$//' {} \;
find "$DST" -name '*.sh' -exec chmod +x {} \;
chown -R lab:lab "$DST"
echo "同步完成"

echo "=== 语法检查 ==="
for f in "$DST"/hadoop/run_cluster.sh "$DST"/hadoop/java/build.sh; do
  bash -n "$f" && echo "  OK $(basename $f)"
done
