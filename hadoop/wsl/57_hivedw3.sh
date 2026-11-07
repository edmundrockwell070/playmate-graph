#!/usr/bin/env bash
# Hive 数仓 v3 —— 强制走 YARN（local.auto 在本环境会导致 MapRedTask code 2）
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HIVE_HOME=/home/lab/apache-hive-3.1.3-bin
export HIVE_CONF_DIR=$HIVE_HOME/conf
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$HIVE_HOME/bin:$PATH

# 固化到 hive-site.xml，避免每次传参
if ! grep -q 'hive.exec.mode.local.auto' "$HIVE_CONF_DIR/hive-site.xml"; then
  python3 - "$HIVE_CONF_DIR/hive-site.xml" <<'PY'
import sys, io, re
p = sys.argv[1]
s = io.open(p, encoding='utf-8').read()
add = """  <property>
    <name>hive.exec.mode.local.auto</name>
    <value>false</value>
  </property>
</configuration>"""
s = s.replace("</configuration>", add, 1)
io.open(p, 'w', encoding='utf-8').write(s)
print("  已固化 local.auto=false")
PY
fi

HIVEOPT="--hiveconf hive.exec.mode.local.auto=false --hiveconf mapreduce.job.reduces=2"

cat > /tmp/dw3.hql <<'HQL'
USE playmate;

DROP TABLE IF EXISTS dws_tag_stat_raw;
CREATE TABLE dws_tag_stat_raw STORED AS ORC AS
SELECT tag, COUNT(DISTINCT appid) AS df FROM dwd_game_tag GROUP BY tag;

DROP TABLE IF EXISTS dws_tag_stat;
CREATE TABLE dws_tag_stat STORED AS ORC AS
SELECT t.tag, t.df, ROUND(t.df * 100.0 / c.total, 4) AS df_ratio
FROM dws_tag_stat_raw t
CROSS JOIN (SELECT COUNT(*) AS total FROM dwd_games) c;

DROP TABLE IF EXISTS dws_genre_stat;
CREATE TABLE dws_genre_stat STORED AS ORC AS
SELECT g AS genre, COUNT(*) AS cnt
FROM (SELECT explode(split(genres, ',')) AS g FROM dwd_games) x
WHERE g != ''
GROUP BY g;

DROP TABLE IF EXISTS dws_coop_stat;
CREATE TABLE dws_coop_stat STORED AS ORC AS
SELECT can_coop, COUNT(*) AS cnt FROM dwd_games GROUP BY can_coop;

DROP TABLE IF EXISTS dws_top_cluster;
CREATE TABLE dws_top_cluster STORED AS ORC AS
SELECT cluster, COUNT(*) AS cnt FROM (
  SELECT CASE
    WHEN df <= 2   THEN '1_极稀有(df<=2)'
    WHEN df <= 10  THEN '2_稀有(3-10)'
    WHEN df <= 50  THEN '3_少见(11-50)'
    WHEN df <= 200 THEN '4_常见(51-200)'
    WHEN df <= 800 THEN '5_通用(201-800)'
    ELSE                '6_噪声(>800)'
  END AS cluster
  FROM dws_tag_stat
) x GROUP BY cluster;
HQL

echo "════════ Hive ETL：建 5 张汇总表 ════════"
hive $HIVEOPT --hiveconf hive.cli.print.header=true -f /tmp/dw3.hql \
  > /tmp/dw3.log 2>&1
echo "退出码=$?"
grep -aE 'FAILED|Error|Exception' /tmp/dw3.log | head -6 || echo "  无错误"
grep -ac 'OK' /tmp/dw3.log | sed 's/^/  成功语句数: /'
