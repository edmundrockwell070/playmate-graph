#!/usr/bin/env bash
# 从 j_clean 生成 Java 流水线所需的 tag_df.tsv 与 game_tagsize.tsv
#
# j_clean 列结构（25 列，tab 分隔）：
#   0 appid | 1 name | 2 developer | 3 publisher | 4 genres(|) | 5 categories(|)
#   6 tags(|) | 7 year | 8 price | ... | 16 positive_ratio | 20..24 coop flags
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$PATH
cd /home/lab/playmate || exit 1

hadoop fs -cat '/playmate/j_clean/part-*' 2>/dev/null > /tmp/jc.tsv
echo "j_clean 行数: $(wc -l < /tmp/jc.tsv)"

python3 - <<'PY'
import collections, io

TAG_COL = 6
cnt = collections.Counter()
sizes = []
n = 0
with io.open('/tmp/jc.tsv', encoding='utf-8') as f:
    for line in f:
        parts = line.rstrip('\n').split('\t')
        if len(parts) <= TAG_COL:
            continue
        n += 1
        tags = [t.strip() for t in parts[TAG_COL].split('|') if t.strip()]
        sizes.append((parts[0], len(tags)))
        for t in set(tags):
            cnt[t] += 1

print(f"  解析行数: {n}")
print(f"  标签数  : {len(cnt)}")
print(f"  平均标签: {sum(s for _, s in sizes)/max(1,len(sizes)):.1f}")

with io.open('tag_df.tsv', 'w', encoding='utf-8', newline='\n') as f:
    for t, c in cnt.most_common():
        f.write(f"{t}\t{c}\n")

with io.open('game_tagsize.tsv', 'w', encoding='utf-8', newline='\n') as f:
    for gid, s in sizes:
        f.write(f"{gid}\t{s}\n")
PY

echo
echo "=== tag_df.tsv 前 6 行 ==="
head -6 tag_df.tsv
echo "=== 总行数 ==="
wc -l tag_df.tsv game_tagsize.tsv | head -2

echo
echo "=== 上传 HDFS ==="
hadoop fs -put -f tag_df.tsv /playmate/tag_df.tsv
hadoop fs -put -f game_tagsize.tsv /playmate/game_tagsize.tsv
hadoop fs -ls /playmate/*.tsv 2>/dev/null | awk '{print "  " $8 "  " $5 " bytes"}'
