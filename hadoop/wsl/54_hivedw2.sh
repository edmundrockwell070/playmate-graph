#!/usr/bin/env bash
# Hive 数仓 v2 —— 避免 CTAS 内嵌标量子查询（会触发 cross product 而失败）
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HIVE_HOME=/home/lab/apache-hive-3.1.3-bin
export HIVE_CONF_DIR=$HIVE_HOME/conf
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$HIVE_HOME/bin:$PATH

echo "════════ Hive 数仓 v2 ════════"

cat > /tmp/dw2.hql <<'HQL'
USE playmate;
SET hive.exec.mode.local.auto=true;
SET hive.auto.convert.join=false;
SET mapreduce.job.reduces=1;

-- 标签统计（df + df_ratio 分两步，避免 CTAS 内嵌子查询）
DROP TABLE IF EXISTS dws_tag_stat_raw;
CREATE TABLE dws_tag_stat_raw STORED AS ORC AS
SELECT tag, COUNT(DISTINCT appid) AS df FROM dwd_game_tag GROUP BY tag;

DROP TABLE IF EXISTS dws_tag_stat;
CREATE TABLE dws_tag_stat STORED AS ORC AS
SELECT t.tag, t.df,
       ROUND(t.df * 100.0 / c.total, 4) AS df_ratio
FROM dws_tag_stat_raw t
CROSS JOIN (SELECT COUNT(*) AS total FROM dwd_games) c
DISTRIBUTE BY t.tag SORT BY t.tag;

-- 类型分布
DROP TABLE IF EXISTS dws_genre_stat;
CREATE TABLE dws_genre_stat STORED AS ORC AS
SELECT g AS genre, COUNT(*) AS cnt
FROM (SELECT explode(split(genres, ',')) AS g FROM dwd_games) x
WHERE g != ''
GROUP BY g;

-- 联机能力
DROP TABLE IF EXISTS dws_coop_stat;
CREATE TABLE dws_coop_stat STORED AS ORC AS
SELECT can_coop, COUNT(*) AS cnt FROM dwd_games GROUP BY can_coop;
HQL

echo "=== 执行 ==="
hive --hiveconf hive.cli.print.header=true -f /tmp/dw2.hql 2>&1 \
  | grep -vE '^(SLF4J|log4j|WARN|INFO|Warning|Job running|Number of reduce|In order|  set |Estimated|MapReduce Jobs|Stage-Stage|Total MapReduce|Launching Job|Ended Job|Kill|Query ID|Time taken)' \
  | tail -25
