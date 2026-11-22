#!/usr/bin/env bash
set -euo pipefail

source /home/lab/pmgvenv/bin/activate
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export PYSPARK_PYTHON=/home/lab/pmgvenv/bin/python
export SPARK_LOCAL_IP=127.0.0.1

jar_dir=/home/lab/graphframes-jars
jar_list=(
  "$jar_dir/graphframes-spark3_2.12-0.12.3.jar"
  "$jar_dir/graphframes-graphx-spark3_2.12-0.12.3.jar"
  "$jar_dir/datasketches-java-6.2.0.jar"
  "$jar_dir/datasketches-memory-3.0.2.jar"
)
jar_classpath=$(IFS=:; echo "${jar_list[*]}")
jar_csv=$(IFS=,; echo "${jar_list[*]}")

cd /home/lab/playmate
exec spark-submit --master 'local[2]' --driver-class-path "$jar_classpath" \
  --jars "$jar_csv" spark/spark_graph.py "$@"
