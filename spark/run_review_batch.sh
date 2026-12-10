#!/usr/bin/env bash
set -euo pipefail

project="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
python_bin="${PYSPARK_PYTHON:-/home/lab/pmgvenv/bin/python}"
export PYSPARK_PYTHON="$python_bin"
export PYTHONDONTWRITEBYTECODE=1
export JAVA_HOME="${JAVA_HOME:-/usr/lib/jvm/java-8-openjdk-amd64}"
export SPARK_LOCAL_IP="${SPARK_LOCAL_IP:-127.0.0.1}"

exec "$(dirname -- "$python_bin")/spark-submit" \
  --master "${SPARK_MASTER:-local[4]}" --driver-memory "${SPARK_DRIVER_MEMORY:-2g}" \
  --conf spark.ui.showConsoleProgress=false \
  --py-files "$project/hadoop/review_nlp.py,$project/hadoop/analyze_reviews.py,$project/hadoop/review_reasons.py" \
  "$project/spark/review_batch.py" "$@"
