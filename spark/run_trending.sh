#!/usr/bin/env bash
set -euo pipefail

project="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$project"
source /home/lab/pmgvenv/bin/activate
export JAVA_HOME=/usr/lib/jvm/java-8-openjdk-amd64
export PYSPARK_PYTHON=/home/lab/pmgvenv/bin/python
export SPARK_LOCAL_IP=127.0.0.1

root="${TRENDING_STEAM_ROOT:-$project/data/out/steam_trending}"
mkdir -p "$root"
exec 9>"$root/run.lock"
if ! flock -n 9; then
  echo "A Steam player-count job is already running for this output directory." >&2
  exit 1
fi

spark_pid=""
producer_pid=""
cleanup() {
  for pid in "$producer_pid" "$spark_pid"; do
    if [[ -n "$pid" ]]; then
      kill -TERM "$pid" 2>/dev/null || true
    fi
  done
  wait || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

spark_args=(--root "$root")
if [[ -n "${TRENDING_STEAM_PUBLISH_TO:-}" ]]; then
  spark_args+=(--publish-to "$TRENDING_STEAM_PUBLISH_TO")
fi
if [[ "${1:-}" =~ ^[0-9]+$ ]]; then
  # Compatibility with the old positional batch count.
  set -- --batches "$@"
fi
spark-submit --master 'local[2]' --driver-memory 1g \
  spark/stream_trending.py "${spark_args[@]}" 9>&- &
spark_pid=$!
python -B spark/trend_event_producer.py --root "$root" "$@" 9>&- &
producer_pid=$!

if ! wait -n "$spark_pid" "$producer_pid"; then
  echo "The Steam collector or Spark job stopped with an error." >&2
  exit 1
fi
if kill -0 "$producer_pid" 2>/dev/null; then
  echo "Spark exited before the Steam collector finished." >&2
  exit 1
fi
producer_pid=""
expected_epoch=$(python - "$root/polls" <<'PY'
from pathlib import Path
import sys
paths = Path(sys.argv[1]).glob("players-*.jsonl")
print(max(int(path.stem.removeprefix("players-")) for path in paths))
PY
)
for _ in $(seq 1 45); do
  if ! kill -0 "$spark_pid" 2>/dev/null; then
    break
  fi
  if python - "$root/latest.json" "$expected_epoch" <<'PY'
import json
from pathlib import Path
import sys
try:
    snapshot = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    sys.exit(0 if snapshot["latest_poll_id"] >= int(sys.argv[2]) else 1)
except (OSError, ValueError, KeyError):
    sys.exit(1)
PY
  then
    echo "Spark published the final Steam poll."
    exit 0
  fi
  sleep 2
done
echo "Spark did not publish the final Steam poll." >&2
exit 1
