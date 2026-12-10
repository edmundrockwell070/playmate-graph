#!/usr/bin/env bash
set -euo pipefail

project="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -z "${SPARK_HOME:-}" ]]; then
  SPARK_HOME="$(/home/lab/pmgvenv/bin/python -c 'from pathlib import Path; import pyspark; print(Path(pyspark.__file__).parent)')"
  export SPARK_HOME
fi
export PYSPARK_PYTHON="${PYSPARK_PYTHON:-/home/lab/pmg-review-topics/bin/python}"
export PYSPARK_DRIVER_PYTHON="$PYSPARK_PYTHON"
export PYTHONDONTWRITEBYTECODE=1
export JAVA_HOME="${JAVA_HOME:-/usr/lib/jvm/java-8-openjdk-amd64}"
export SPARK_LOCAL_IP="${SPARK_LOCAL_IP:-127.0.0.1}"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1

exec "${SPARK_SUBMIT:-/home/lab/pmgvenv/bin/spark-submit}" \
  --master "${SPARK_MASTER:-local[4]}" --driver-memory "${SPARK_DRIVER_MEMORY:-2g}" \
  --conf spark.ui.showConsoleProgress=false \
  --py-files "$project/hadoop/review_nlp.py,$project/hadoop/analyze_reviews.py,$project/hadoop/review_reasons.py" \
  "$project/spark/review_topics.py" "$@"
