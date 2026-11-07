#!/usr/bin/env bash
# 生成 Java 流水线所需的辅助 tsv，并上传到 HDFS
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$PATH
cd /home/lab/playmate || exit 1

echo "=== 本地已有 tsv ==="
ls -l tag_df.tsv tag_counts.tsv game_tagsize.tsv 2>/dev/null

echo
echo "=== 从 HDFS j_clean 重新生成 tag_df ==="
# tag_df = 每个标签出现在多少款游戏里（文档频次）
hadoop fs -cat '/playmate/j_clean/part-*' 2>/dev/null > /tmp/jc.tsv
wc -l /tmp/jc.tsv

python3 - <<'PY'
import collections, io
cnt = collections.Counter()
n = 0
with io.open('/tmp/jc.tsv', encoding='utf-8') as f:
    for line in f:
        parts = line.rstrip('\n').split('\t')
        if len(parts) < 2:
            continue
        n += 1
        # 清洗后的行：appid \t name \t ... \t tags(逗号分隔) ...
        # 优先找 tags 列；退化方案：扫描所有列里的逗号分隔标签
        tags = None
        for p in parts[1:]:
            if ',' in p and len(p.split(',')) >= 2:
                tags = p
                break
        if not tags:
            continue
        for t in set(x.strip() for x in tags.split(',') if x.strip()):
            cnt[t] += 1

print(f"  解析行数: {n}")
print(f"  标签数: {len(cnt)}")
with io.open('tag_df.tsv', 'w', encoding='utf-8', newline='\n') as f:
    for t, c in cnt.most_common():
        f.write(f"{t}\t{c}\n")
PY

echo
echo "=== tag_df.tsv ==="
wc -l tag_df.tsv
head -8 tag_df.tsv

echo
echo "=== 上传到 HDFS ==="
hadoop fs -put -f tag_df.tsv /playmate/tag_df.tsv
hadoop fs -put -f game_tagsize.tsv /playmate/game_tagsize.tsv 2>/dev/null || echo "  game_tagsize.tsv 待 J4 前生成"
hadoop fs -ls /playmate/*.tsv 2>/dev/null | awk '{print "  " $8 "  " $5}'
