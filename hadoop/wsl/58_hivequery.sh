#!/usr/bin/env bash
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HIVE_HOME=/home/lab/apache-hive-3.1.3-bin
export HIVE_CONF_DIR=$HIVE_HOME/conf
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$HIVE_HOME/bin:$PATH
H="hive --database playmate --hiveconf hive.exec.mode.local.auto=false"

echo "════════ 数仓查询验证 ════════"

echo
echo "【1】标签规模分布（决定 MAX_DF 的数据依据）"
$H --hiveconf hive.cli.print.header=true -e "SELECT cluster, cnt FROM dws_top_cluster ORDER BY cluster;" 2>/dev/null | grep -vE '^(SLF4J|log4j|WARN)'

echo
echo "【2】df 最大的 10 个标签（应被 IDF 过滤掉）"
$H --hiveconf hive.cli.print.header=true -e "SELECT tag, df, df_ratio FROM dws_tag_stat ORDER BY df DESC LIMIT 10;" 2>/dev/null | grep -vE '^(SLF4J|log4j|WARN)'

echo
echo "【3】df 最小的 8 个标签（高区分度）"
$H --hiveconf hive.cli.print.header=true -e "SELECT tag, df, df_ratio FROM dws_tag_stat ORDER BY df ASC LIMIT 8;" 2>/dev/null | grep -vE '^(SLF4J|log4j|WARN)'

echo
echo "【4】类型 Top 10"
$H --hiveconf hive.cli.print.header=true -e "SELECT genre, cnt FROM dws_genre_stat ORDER BY cnt DESC LIMIT 10;" 2>/dev/null | grep -vE '^(SLF4J|log4j|WARN)'

echo
echo "【5】联机能力分布"
$H --hiveconf hive.cli.print.header=true -e "SELECT can_coop, cnt FROM dws_coop_stat ORDER BY can_coop DESC;" 2>/dev/null | grep -vE '^(SLF4J|log4j|WARN)'

echo
echo "【6】标签总数（与 MR3a 基线 426 交叉验证）"
$H -e "SELECT COUNT(*) FROM dws_tag_stat;" 2>/dev/null | grep -vE '^(SLF4J|log4j|WARN)'
