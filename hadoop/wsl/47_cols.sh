#!/usr/bin/env bash
echo "=== j_clean 前 2 行的列结构 ==="
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$PATH

hadoop fs -cat '/playmate/j_clean/part-*' 2>/dev/null | head -2 > /tmp/sample.txt
python3 - <<'PY'
import io
with io.open('/tmp/sample.txt', encoding='utf-8') as f:
    for i, line in enumerate(f, 1):
        parts = line.rstrip('\n').split('\t')
        print(f"--- 行{i}：共 {len(parts)} 列 ---")
        for j, p in enumerate(parts):
            v = p if len(p) < 70 else p[:70] + '...'
            print(f"  [{j:2d}] {v}")
        print()
PY
