#!/usr/bin/env bash
# 编译并打包 Java 原生 MapReduce（无 Maven 路线）
set -euo pipefail

export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export HADOOP_HOME=/home/lab/hadoop-3.3.6
export HADOOP_CONF_DIR=$HADOOP_HOME/etc/hadoop
export PATH=$JAVA_HOME/bin:$HADOOP_HOME/bin:$PATH

J=/home/lab/playmate/hadoop/java
cd "$J" || exit 1

echo "=== [1/4] 编译 ==="
HCP=$(hadoop classpath)
GSON=$J/lib/gson-2.10.1.jar
[ -f "$GSON" ] || { echo "缺 gson"; exit 1; }

rm -rf build && mkdir -p build/classes
find src/main/java -name '*.java' > build/sources.txt
echo "  源文件 $(wc -l < build/sources.txt) 个"

javac -encoding UTF-8 -source 8 -target 8 \
  -cp "$HCP:$GSON" -d build/classes @build/sources.txt 2>&1 \
  | grep -v 'bootstrap class path' || true

if [ ! -d build/classes/playmate ]; then
  echo "  ✗ 编译失败"
  exit 1
fi
echo "  ✓ 编译通过，类文件 $(find build/classes -name '*.class' | wc -l) 个"

echo
echo "=== [2/4] 打 fat jar ==="
rm -rf build/fatjar && mkdir -p build/fatjar
cp -r build/classes/* build/fatjar/
cd build/fatjar
jar xf "$GSON" 2>/dev/null || true
rm -rf META-INF/*.SF META-INF/*.DSA META-INF/*.RSA 2>/dev/null || true
mkdir -p "$J/target"
jar cf "$J/target/playmate-mr.jar" .
cd "$J"

echo
echo "=== [3/4] 产物 ==="
ls -lh target/playmate-mr.jar | awk '{print "  大小 " $5}'
echo "  作业类："
unzip -l target/playmate-mr.jar 2>/dev/null | grep -E 'playmate/Job.*\.class' | awk '{print "    " $4}'

echo
echo "=== [4/4] gson 已内嵌 ==="
unzip -l target/playmate-mr.jar 2>/dev/null | grep -c 'com/google/gson' | sed 's/^/  gson 类文件数: /'
