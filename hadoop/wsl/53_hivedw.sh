#!/usr/bin/env bash
# Hive 数仓：建库建表 + 加载 MR 产出 + 统计查询
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HIVE_HOME=/home/lab/apache-hive-3.1.3-bin
export HIVE_CONF_DIR=$HIVE_HOME/conf
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$HIVE_HOME/bin:$PATH

cd /home/lab/playmate || exit 1

echo "════════ Hive 数仓 ════════"

# 抽取清洗数据成 tsv（供 Hive 建外部表）
echo "=== 准备源数据 ==="
hadoop fs -cat '/playmate/clean/part-*' > /tmp/clean.tsv 2>/dev/null
wc -l /tmp/clean.tsv

# 转成 Hive 友好的格式：appid, name, developer, genres, tags, year, price, positive_ratio, coop
python3 - <<'PY'
import io, csv
rows = 0
with io.open('/tmp/clean.tsv', encoding='utf-8') as f, \
     io.open('/tmp/games.tsv', 'w', encoding='utf-8', newline='') as o:
    for line in f:
        p = line.rstrip('\n').split('\t')
        if len(p) < 25:
            continue
        appid, name = p[0], p[1].replace('\t',' ')
        genres, tags = p[4].replace('|',','), p[6].replace('|',',')
        year, price, ratio = p[7], p[8], p[16]
        coop = '1' if any(x.strip() not in ('', '0', 'False', 'false') for x in p[20:25]) else '0'
        o.write('\t'.join([appid,name,p[2],genres,tags,year,price,ratio,coop]) + '\n')
        rows += 1
print(f"  转换 {rows} 行")
PY

head -2 /tmp/games.tsv

hadoop fs -mkdir -p /playmate/dw/games
hadoop fs -put -f /tmp/games.tsv /playmate/dw/games/games.tsv
echo "  已上传 HDFS"

# ---- Hive SQL ----
cat > /tmp/dw.hql <<'HQL'
CREATE DATABASE IF NOT EXISTS playmate
  COMMENT 'Steam 游戏推荐数仓'
  LOCATION '/user/hive/warehouse/playmate.db';

USE playmate;

DROP TABLE IF EXISTS dwd_games;
CREATE EXTERNAL TABLE dwd_games (
  appid        STRING COMMENT '游戏ID',
  name         STRING COMMENT '名称',
  developer    STRING COMMENT '开发商',
  genres       STRING COMMENT '类型(逗号分隔)',
  tags         STRING COMMENT '标签(逗号分隔)',
  year         STRING COMMENT '发行年',
  price        STRING COMMENT '价格',
  pos_ratio    STRING COMMENT '好评率',
  can_coop     STRING COMMENT '是否可联机'
)
ROW FORMAT DELIMITED FIELDS TERMINATED BY '\t'
STORED AS TEXTFILE
LOCATION '/playmate/dw/games';

-- 标签明细表（一行一标签，供 explode 统计）
DROP TABLE IF EXISTS dwd_game_tag;
CREATE TABLE dwd_game_tag STORED AS ORC AS
SELECT appid, name, tag
FROM dwd_games
LATERAL VIEW explode(split(tags, ',')) t AS tag
WHERE tag != '';

-- 标签统计表（对应 MR3a 的 tag_df，用 SQL 重算一遍做交叉验证）
DROP TABLE IF EXISTS dws_tag_stat;
CREATE TABLE dws_tag_stat STORED AS ORC AS
SELECT tag,
       COUNT(DISTINCT appid) AS df,
       ROUND(COUNT(DISTINCT appid) * 100.0 / (SELECT COUNT(*) FROM dwd_games), 2) AS df_ratio
FROM dwd_game_tag
GROUP BY tag;

-- 类型分布
DROP TABLE IF EXISTS dws_genre_stat;
CREATE TABLE dws_genre_stat STORED AS ORC AS
SELECT g, COUNT(*) AS cnt
FROM (SELECT explode(split(genres, ',')) AS g FROM dwd_games) x
WHERE g != ''
GROUP BY g
ORDER BY cnt DESC;

-- 联机能力分布
DROP TABLE IF EXISTS dws_coop_stat;
CREATE TABLE dws_coop_stat AS
SELECT can_coop, COUNT(*) AS cnt,
       ROUND(COUNT(*) * 100.0 / (SELECT COUNT(*) FROM dwd_games), 2) AS ratio
FROM dwd_games GROUP BY can_coop;
HQL

echo
echo "=== 执行 Hive DDL + ETL ==="
hive --hiveconf hive.cli.print.header=true -f /tmp/dw.hql 2>&1 | grep -vE '^(SLF4J|log4j|WARN|INFO|Hive-on-MR is deprecated)' | tail -30
