#!/usr/bin/env bash
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HBASE_HOME=/home/lab/hbase-2.4.18
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$HBASE_HOME/bin:$PATH

echo "=== 21 个 ERROR 是什么 ==="
grep -a 'ERROR' /tmp/hb_put.log 2>/dev/null | head -4 | cut -c1-150 | sed 's/^/  /'

echo
echo "=== 表结构 ==="
cat > /tmp/q1.txt <<'EOF'
describe 'games'
exit
EOF
hbase shell /tmp/q1.txt 2>&1 | grep -avE '^(SLF4J|log4j|WARN|HBase Shell|Use |Version|Took|For )' | grep -a . | head -12

echo
echo "=== get 单行（appid=10 Counter-Strike）==="
cat > /tmp/q2.txt <<'EOF'
get 'games', '10'
exit
EOF
hbase shell /tmp/q2.txt 2>&1 | grep -avE '^(SLF4J|log4j|WARN|HBase Shell|Use |Version|Took|For )' | grep -a . | head -25

echo
echo "=== 倒排查询：找所有带 Co-op 标签的游戏（前 5）==="
cat > /tmp/q3.txt <<'EOF'
scan 'game_tag', {STARTROW => 'Co-op|', STOPROW => 'Co-op|}', LIMIT => 5}
exit
EOF
hbase shell /tmp/q3.txt 2>&1 | grep -avE '^(SLF4J|log4j|WARN|HBase Shell|Use |Version|Took|For )' | grep -a . | head -12

echo
echo "=== 范围扫描：联机游戏中的 RPG（模拟推荐候选集）==="
cat > /tmp/q4.txt <<'EOF'
scan 'games', {LIMIT => 3, FILTER => "SingleColumnValueFilter('rel','coop',=,'binary:1')", COLUMNS => ['info:name','info:year','rel:coop']}
exit
EOF
hbase shell /tmp/q4.txt 2>&1 | grep -avE '^(SLF4J|log4j|WARN|HBase Shell|Use |Version|Took|For )' | grep -a . | head -12
