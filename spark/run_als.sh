#!/usr/bin/env bash
set -euo pipefail

source /home/lab/pmgvenv/bin/activate
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export PYSPARK_PYTHON=/home/lab/pmgvenv/bin/python
export SPARK_LOCAL_IP=127.0.0.1

cd /home/lab/playmate
exec spark-submit --master 'local[2]' spark/spark_als.py "$@"
