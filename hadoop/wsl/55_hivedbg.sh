#!/usr/bin/env bash
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HIVE_HOME=/home/lab/apache-hive-3.1.3-bin
export HIVE_CONF_DIR=$HIVE_HOME/conf
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$HIVE_HOME/bin:$PATH

echo "=== 1. 简单查询是否可用（不触发 MR）==="
hive --database playmate -e "SELECT COUNT(*) FROM dwd_games;" 2>&1 | grep -vE '^(SLF4J|log4j)' | tail -6

echo
echo "=== 2. group by 查询报错详情 ==="
hive --database playmate -e "SELECT tag, COUNT(DISTINCT appid) AS df FROM dwd_game_tag GROUP BY tag LIMIT 5;" \
  > /tmp/h1.log 2>&1
grep -aE 'FAILED|Error|Exception|Caused by' /tmp/h1.log | head -12

echo
echo "=== 3. 表是否建成功 ==="
hive --database playmate -e "SHOW TABLES;" 2>&1 | grep -vE '^(SLF4J|log4j)' | tail -8

echo
echo "=== 4. dwd_game_tag 行数 ==="
hive --database playmate -e "SELECT COUNT(*) FROM dwd_game_tag;" 2>&1 | grep -vE '^(SLF4J|log4j)' | tail -4
