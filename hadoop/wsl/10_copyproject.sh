#!/usr/bin/env bash
# 第 9 步：复制项目到 ext4（不要跑在 /mnt/c 上）+ 跑 MapReduce
set -e
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop
export PATH=$PATH:$HADOOP_HOME/bin:$HADOOP_HOME/sbin

SRC=/mnt/c/Users/32137/Desktop/产品开发实践/playmate-graph
DST=/home/lab/playmate

echo "=== 1. 复制项目到 ext4 ==="
if [ -d "$DST" ]; then
  echo "  已存在，用 rsync 同步最新代码"
  rsync -a --exclude='__pycache__' --exclude='*.pyc' --exclude='_api.log' --exclude='_api.err' \
    "$SRC"/ "$DST"/
else
  mkdir -p "$DST"
  rsync -a --exclude='__pycache__' --exclude='*.pyc' --exclude='_api.log' --exclude='_api.err' \
    "$SRC"/ "$DST"/
fi
chown -R lab:lab "$DST"
echo "  -> $DST ($(du -sh $DST | cut -f1))"

echo
echo "=== 2. 统一行尾（Windows 编辑的文件可能带 CRLF）==="
find "$DST" -name '*.sh' -exec sed -i 's/\r$//' {} +
chmod +x "$DST"/bootstrap.sh "$DST"/hadoop/run_cluster.sh "$DST"/hadoop/java/build.sh 2>/dev/null || true
echo "  完成"

echo
echo "=== 3. 数据完整性检查 ==="
for f in data/raw/kg_games.jsonl data/out/mr1_clean.tsv data/out/mr4c_topk.tsv; do
  if [ -f "$DST/$f" ]; then
    echo "  OK   $f ($(wc -l < "$DST/$f") 行)"
  else
    echo "  MISS $f"
  fi
done

echo
echo "=== 4. 检查 streaming 脚本完整性 ==="
ls "$DST/hadoop/streaming/"*/ 2>/dev/null | head -30
echo -n "  streaming 脚本总数: "
find "$DST/hadoop/streaming" -name '*.py' | wc -l
