#!/usr/bin/env bash
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$PATH

echo "=== clean 输出的完整 25 列（第 1 行）==="
hadoop fs -cat '/playmate/clean/part-*' 2>/dev/null | head -1 > /tmp/c1.txt
python3 - <<'PY'
import io
p = io.open('/tmp/c1.txt', encoding='utf-8').read().rstrip('\n').split('\t')
for i, v in enumerate(p):
    print(f"  [{i:2d}] {v[:60]}")
PY

echo
echo "=== 后 6 列在 5 行里的取值（找 coop 列）==="
hadoop fs -cat '/playmate/clean/part-*' 2>/dev/null | head -5 > /tmp/c5.txt
python3 - <<'PY'
import io
for ln, line in enumerate(io.open('/tmp/c5.txt', encoding='utf-8'), 1):
    p = line.rstrip('\n').split('\t')
    tail = p[-8:] if len(p) >= 8 else p
    print(f"  行{ln}: {tail}")
PY
