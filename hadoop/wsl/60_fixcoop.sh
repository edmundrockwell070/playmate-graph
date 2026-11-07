#!/usr/bin/env bash
# 修正 coop 列：索引 21 = 可联机标志（20 是别的标志）
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HIVE_HOME=/home/lab/apache-hive-3.1.3-bin
export HIVE_CONF_DIR=$HIVE_HOME/conf
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$HIVE_HOME/bin:$PATH

cd /home/lab/playmate || exit 1

echo "=== 重新生成 games.tsv（coop=col21）==="
python3 - <<'PY'
import io
rows = 0
coop_cnt = 0
with io.open('/tmp/clean.tsv', encoding='utf-8') as f, \
     io.open('/tmp/games.tsv', 'w', encoding='utf-8', newline='') as o:
    for line in f:
        p = line.rstrip('\n').split('\t')
        if len(p) < 25:
            continue
        appid, name = p[0], p[1].replace('\t', ' ')
        genres, tags = p[4].replace('|', ','), p[6].replace('|', ',')
        year, price, ratio = p[7], p[8], p[16]
        coop = '1' if p[21].strip() in ('1', 'True', 'true') else '0'
        if coop == '1':
            coop_cnt += 1
        o.write('\t'.join([appid, name, p[2], genres, tags, year, price, ratio, coop]) + '\n')
        rows += 1
print(f"  行数 {rows}，可联机 {coop_cnt}（{coop_cnt*100.0/rows:.2f}%）")
PY

hadoop fs -put -f /tmp/games.tsv /playmate/dw/games/games.tsv

echo
echo "=== 重建 dwd + 汇总表 ==="
cat > /tmp/fix.hql <<'HQL'
USE playmate;
SET hive.exec.mode.local.auto=false;
SET mapreduce.job.reduces=2;

DROP TABLE IF EXISTS dwd_games;
CREATE EXTERNAL TABLE dwd_games (
  appid STRING, name STRING, developer STRING, genres STRING, tags STRING,
  year STRING, price STRING, pos_ratio STRING, can_coop STRING
)
ROW FORMAT DELIMITED FIELDS TERMINATED BY '\t'
STORED AS TEXTFILE LOCATION '/playmate/dw/games';

DROP TABLE IF EXISTS dwd_game_tag;
CREATE TABLE dwd_game_tag STORED AS ORC AS
SELECT appid, name, tag FROM dwd_games
LATERAL VIEW explode(split(tags, ',')) t AS tag WHERE tag != '';

DROP TABLE IF EXISTS dws_tag_stat_raw;
CREATE TABLE dws_tag_stat_raw STORED AS ORC AS
SELECT tag, COUNT(DISTINCT appid) AS df FROM dwd_game_tag GROUP BY tag;

DROP TABLE IF EXISTS dws_tag_stat;
CREATE TABLE dws_tag_stat STORED AS ORC AS
SELECT t.tag, t.df, ROUND(t.df * 100.0 / c.total, 4) AS df_ratio
FROM dws_tag_stat_raw t CROSS JOIN (SELECT COUNT(*) AS total FROM dwd_games) c;

DROP TABLE IF EXISTS dws_coop_stat;
CREATE TABLE dws_coop_stat STORED AS ORC AS
SELECT can_coop, COUNT(*) AS cnt,
       ROUND(COUNT(*) * 100.0 / (SELECT COUNT(*) FROM dwd_games), 2) AS pct
FROM dwd_games GROUP BY can_coop;

DROP TABLE IF EXISTS dws_genre_stat;
CREATE TABLE dws_genre_stat STORED AS ORC AS
SELECT g AS genre, COUNT(*) AS cnt
FROM (SELECT explode(split(genres, ',')) AS g FROM dwd_games) x
WHERE g != '' GROUP BY g;

DROP TABLE IF EXISTS dws_top_cluster;
CREATE TABLE dws_top_cluster STORED AS ORC AS
SELECT cluster, COUNT(*) AS cnt FROM (
  SELECT CASE
    WHEN df <= 2 THEN '1_极稀有(df<=2)' WHEN df <= 10 THEN '2_稀有(3-10)'
    WHEN df <= 50 THEN '3_少见(11-50)' WHEN df <= 200 THEN '4_常见(51-200)'
    WHEN df <= 800 THEN '5_通用(201-800)' ELSE '6_噪声(>800)' END AS cluster
  FROM dws_tag_stat) x GROUP BY cluster;
HQL

hive --hiveconf hive.cli.print.header=true -f /tmp/fix.hql > /tmp/fix.log 2>&1
echo "退出码=$?"
grep -aE 'FAILED|Error' /tmp/fix.log | head -4 || echo "  无错误"

echo
echo "=== 联机分布（修正后）==="
hive --database playmate --hiveconf hive.exec.mode.local.auto=false \
  --hiveconf hive.cli.print.header=true \
  -e "SELECT can_coop, cnt, pct FROM dws_coop_stat ORDER BY can_coop DESC;" 2>/dev/null \
  | grep -vE '^(SLF4J|log4j|WARN)'
