#!/usr/bin/env bash
# HBase 建表 + 导入 + 查询验证
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HBASE_HOME=/home/lab/hbase-2.4.18
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$HBASE_HOME/bin:$PATH
cd /home/lab/playmate || exit 1

echo "════════ HBase 建模与导入 ════════"

# ---------- 1. 建表 ----------
# 设计说明：
#   games     rowkey = appid（定长数字，天然按 ID 有序，避免热点需加盐；
#             本场景 3,758 行规模小，热点风险低于范围扫描需求）
#             cf=info（名称/开发商/年份/价格/好评率）
#             cf=tag （每列一个标签，便于范围扫描与版本演化）
#             cf=rel （联机能力、相似游戏快照）
#   game_tag  rowkey = tag\x00appid（倒排，按标签查游戏）
#             cf=t（name）
echo "=== 1. 建表 ==="
cat > /tmp/hb_create.txt <<'EOF'
disable 'games' 
drop 'games'
disable 'game_tag'
drop 'game_tag'
create 'games', {NAME => 'info', VERSIONS => 1, BLOOMFILTER => 'ROW'}, {NAME => 'tag', VERSIONS => 1}, {NAME => 'rel', VERSIONS => 1}
create 'game_tag', {NAME => 't', VERSIONS => 1, BLOOMFILTER => 'ROWCOL'}
list
exit
EOF

# 先尝试 drop（表不存在会报错，忽略）
echo "disable 'games'; drop 'games'" | hbase shell >/dev/null 2>&1 || true
echo "disable 'game_tag'; drop 'game_tag'" | hbase shell >/dev/null 2>&1 || true

cat > /tmp/hb_c.hql <<'EOF'
create 'games', {NAME => 'info', VERSIONS => 1, BLOOMFILTER => 'ROW'}, {NAME => 'tag', VERSIONS => 1}, {NAME => 'rel', VERSIONS => 1}
create 'game_tag', {NAME => 't', VERSIONS => 1, BLOOMFILTER => 'ROWCOL'}
exit
EOF
hbase shell /tmp/hb_c.hql 2>&1 | grep -avE '^(SLF4J|log4j|WARN|HBase Shell|Use |Version|Took|For )' | grep -a . | head -8

echo
echo "=== 2. 生成导入脚本 ==="
python3 - <<'PY'
import io
rows = 0
out = io.open('/tmp/hb_put.txt', 'w', encoding='utf-8', newline='\n')
with io.open('/tmp/clean.tsv', encoding='utf-8') as f:
    for line in f:
        p = line.rstrip('\n').split('\t')
        if len(p) < 25:
            continue
        appid = p[0]
        name = p[1].replace("'", "").replace('\t', ' ')
        dev = p[2].replace("'", "")
        year, price, ratio = p[7], p[8], p[16]
        coop = '1' if p[24].strip() in ('1', 'True', 'true') else '0'
        tags = [t.strip().replace("'", "") for t in p[6].split('|') if t.strip()]

        out.write("put 'games', '%s', 'info:name', '%s'\n" % (appid, name))
        out.write("put 'games', '%s', 'info:developer', '%s'\n" % (appid, dev))
        out.write("put 'games', '%s', 'info:year', '%s'\n" % (appid, year))
        out.write("put 'games', '%s', 'info:price', '%s'\n" % (appid, price))
        out.write("put 'games', '%s', 'info:pos_ratio', '%s'\n" % (appid, ratio))
        out.write("put 'games', '%s', 'rel:coop', '%s'\n" % (appid, coop))
        out.write("put 'games', '%s', 'rel:tag_count', '%d'\n" % (appid, len(tags)))
        for i, t in enumerate(tags[:20]):
            out.write("put 'games', '%s', 'tag:t%02d', '%s'\n" % (appid, i, t))
            # 倒排表：按标签查游戏
            out.write("put 'game_tag', '%s|%s', 't:name', '%s'\n" % (t, appid, name))
        rows += 1
out.write("exit\n")
out.close()
print("  生成 %d 款游戏的 put 语句" % rows)
PY

wc -l /tmp/hb_put.txt | sed 's/^/  put 语句 /'

echo
echo "=== 3. 执行导入（约 1-2 分钟）==="
time hbase shell /tmp/hb_put.txt > /tmp/hb_put.log 2>&1
echo "  退出码=$?"
grep -ac 'ERROR' /tmp/hb_put.log | sed 's/^/  ERROR 数: /'

echo
echo "=== 4. 验证 ==="
cat > /tmp/hb_v.txt <<'EOF'
count 'games'
count 'game_tag'
get 'games', '10'
scan 'games', {LIMIT => 2, COLUMNS => ['info:name', 'info:year', 'rel:coop']}
exit
EOF
hbase shell /tmp/hb_v.txt 2>&1 | grep -avE '^(SLF4J|log4j|WARN|HBase Shell|Use |Version|Took|For )' | grep -a . | head -30
