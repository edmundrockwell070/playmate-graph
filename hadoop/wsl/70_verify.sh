#!/usr/bin/env bash
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HBASE_HOME=/home/lab/hbase-2.4.18
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$HBASE_HOME/bin:$PATH

echo "════════ HBase 数据完整性 ════════"
cat > /tmp/ck.txt <<'EOF'
count 'games'
count 'game_tag'
exit
EOF
hbase shell /tmp/ck.txt 2>&1 | grep -aE '^[0-9]+ row' | sed 's/^/  /'

echo
echo "════════ Hive 数据完整性 ════════"
cat > /tmp/ck2.hql <<'HQL'
USE playmate;
SELECT 'dwd_games' AS t, COUNT(*) AS n FROM dwd_games
UNION ALL SELECT 'dwd_game_tag', COUNT(*) FROM dwd_game_tag
UNION ALL SELECT 'dws_tag_stat', COUNT(*) FROM dws_tag_stat
UNION ALL SELECT 'dws_genre_stat', COUNT(*) FROM dws_genre_stat
UNION ALL SELECT 'dws_coop_stat', COUNT(*) FROM dws_coop_stat
UNION ALL SELECT 'dws_top_cluster', COUNT(*) FROM dws_top_cluster;
HQL
hive --hiveconf hive.exec.mode.local.auto=false --hiveconf hive.cli.print.header=true \
  -f /tmp/ck2.hql 2>/dev/null | grep -avE '^(SLF4J|log4j|WARN)' | grep -aE 'dwd_|dws_'

echo
echo "════════ 与基线交叉验证 ════════"
echo "  MR3a tag_df  基线 426"
echo "  Hive 标签数  $(hive --database playmate --hiveconf hive.exec.mode.local.auto=false -e 'SELECT COUNT(*) FROM dws_tag_stat;' 2>/dev/null | grep -aoE '^[0-9]+$' | head -1)"
echo "  HBase games  3758 / game_tag 72072"
