#!/usr/bin/env bash
# Optional Spark demo. The regular website does not depend on this process.
set -euo pipefail

source /home/lab/pmgvenv/bin/activate
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export PYSPARK_PYTHON=/home/lab/pmgvenv/bin/python
export SPARK_LOCAL_IP=127.0.0.1
cd /home/lab/playmate

batches="${1:-120}"
spark_pid=""
producer_pid=""
root=/home/lab/playmate/data/out/spark_trending
mkdir -p "$root"
exec 9>"$root/run.lock"
if ! flock -n 9; then
  echo "Spark trending demo is already running. Keep the existing window open." >&2
  exit 1
fi
cleanup() {
  if [[ -n "$producer_pid" ]]; then
    kill -TERM "$producer_pid" 2>/dev/null || true
    wait "$producer_pid" 2>/dev/null || true
  fi
  if [[ -n "$spark_pid" ]]; then
    kill -TERM "$spark_pid" 2>/dev/null || true
    wait "$spark_pid" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

echo "Starting optional Spark Structured Streaming demo (synthetic events only)..."
spark-submit --master 'local[2]' --driver-memory 1g \
  spark/stream_trending.py 9>&- &
spark_pid=$!

python spark/trend_event_producer.py --batches "$batches" 9>&- &
producer_pid=$!
wait -n "$spark_pid" "$producer_pid"
if kill -0 "$producer_pid" 2>/dev/null; then
  echo "Spark job stopped before the event producer completed. Check the output above." >&2
  exit 1
fi
producer_pid=""
expected_epoch=$(python - "$root/events" <<'PY'
from pathlib import Path
import sys
latest = max(Path(sys.argv[1]).glob("tick-*.jsonl"))
print(int(latest.stem.split("-")[1]) * 5 + 5)
PY
)
echo "Producer finished; waiting for Spark to publish the last window..."
published=false
for i in $(seq 1 45); do
  if ! kill -0 "$spark_pid" 2>/dev/null; then
    echo "Spark job exited before the final batch was published." >&2
    exit 1
  fi
  if python - "$root/latest.json" "$expected_epoch" <<'PY'
from datetime import datetime
import json
from pathlib import Path
import sys
try:
    result = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    actual = int(datetime.fromisoformat(result["as_of"]).timestamp())
    sys.exit(0 if actual >= int(sys.argv[2]) else 1)
except (FileNotFoundError, ValueError, KeyError, json.JSONDecodeError):
    sys.exit(1)
PY
  then
    published=true
    break
  fi
  sleep 2
done
if [[ "$published" != true ]]; then
  echo "Spark did not publish the final window within 90 seconds." >&2
  exit 1
fi
echo "Demo finished. The regular simulated leaderboard remains available."
