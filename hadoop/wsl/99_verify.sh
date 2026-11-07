#!/usr/bin/env bash
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HIVE_HOME=/home/lab/apache-hive-3.1.3-bin
export HBASE_HOME=/home/lab/hbase-2.4.18
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$HIVE_HOME/bin:$HBASE_HOME/bin:$PATH

echo "════════════ 全套验收 ════════════"
date '+%Y-%m-%d %H:%M:%S'

echo
echo "【1】Hadoop 服务（systemd）"
for s in hadoop-namenode hadoop-datanode hadoop-secondarynamenode hadoop-resourcemanager hadoop-nodemanager; do
  printf "  %-30s %-9s %s\n" "$s" "$(systemctl is-active $s)" "$(systemctl is-enabled $s 2>/dev/null)"
done

echo
echo "【2】Java 进程（8 个）"
jps 2>/dev/null | grep -v Jps | awk '{printf "  %-28s %s\n", $2, $1}'

echo
echo "【3】YARN / HBase / HDFS"
timeout 20 yarn node -list 2>/dev/null | grep -aE 'RUNNING|Total' | sed 's/^/  /'
curl -s --max-time 5 http://127.0.0.1:16010/ -o /dev/null -w "  HBase Master HTTP %{http_code}\n"
timeout 15 hadoop fs -ls /playmate 2>/dev/null | awk 'NR>1{print "  " $8}'

echo
echo "【4】Streaming MR 基线校验"
cd /home/lab/playmate
for d in clean cooc tag_df rules postings tagsize sim topk; do
  n=$(timeout 60 hadoop fs -cat "/playmate/$d/part-*" 2>/dev/null | wc -l)
  printf "  %-10s %7s\n" "$d" "$n"
done

echo
echo "【5】Java MR 产出"
for d in j_clean j_cooc j_postings j_sim j_topk; do
  n=$(timeout 60 hadoop fs -cat "/playmate/$d/part-*" 2>/dev/null | wc -l)
  printf "  %-12s %7s\n" "$d" "$n"
done

echo
echo "【6】Hive 数仓"
cat > /tmp/v.hql <<'HQL'
USE playmate;
SELECT 'dwd_games', COUNT(*) FROM dwd_games
UNION ALL SELECT 'dwd_game_tag', COUNT(*) FROM dwd_game_tag
UNION ALL SELECT 'dws_tag_stat', COUNT(*) FROM dws_tag_stat
UNION ALL SELECT 'dws_genre_stat', COUNT(*) FROM dws_genre_stat
UNION ALL SELECT 'dws_coop_stat', COUNT(*) FROM dws_coop_stat;
HQL
timeout 400 hive --hiveconf hive.exec.mode.local.auto=false -f /tmp/v.hql 2>/dev/null \
  | grep -aE 'dwd_|dws_' | awk -F'\t' '{printf "  %-16s %7s\n", $1, $2}'

echo
echo "【7】HBase 表"
cat > /tmp/v.txt <<'EOF'
count 'games'
count 'game_tag'
exit
EOF
timeout 90 hbase shell /tmp/v.txt 2>/dev/null | grep -aE 'row\(s\)' | sed 's/^/  /'

echo
echo "【8】后端接口（Windows 可访问）"
for u in /api/health /api/overview /api/recommend/game/252490; do
  c=$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 "http://127.0.0.1:8000$u" 2>/dev/null)
  printf "  %-34s %s\n" "$u" "$c"
done
curl -s --max-time 8 http://127.0.0.1:8000/api/health 2>/dev/null | sed 's/^/  /'

echo
echo "【9】报告产物"
ls -lh /home/lab/playmate/docs/实验报告.* 2>/dev/null | awk '{printf "  %-22s %s\n", $9, $5}'
