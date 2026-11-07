#!/usr/bin/env bash
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export PATH=$JAVA_HOME/bin:$PATH
J=/home/lab/playmate/hadoop/java
JAR=$J/target/playmate-mr.jar

echo "=== 产物 ==="
ls -lh "$JAR" | awk '{print "  " $5 "  " $9}'

echo
echo "=== 作业类 ==="
jar tf "$JAR" | grep -E '^playmate/Job.*\.class$' | sed 's/^/  /'

echo
echo "=== gson 是否内嵌 ==="
n=$(jar tf "$JAR" | grep -c '^com/google/gson')
echo "  gson 类文件数: $n"

echo
echo "=== Main-Class ==="
unzip -p "$JAR" META-INF/MANIFEST.MF 2>/dev/null || jar xf "$JAR" META-INF/MANIFEST.MF 2>/dev/null && cat META-INF/MANIFEST.MF 2>/dev/null | head -5
