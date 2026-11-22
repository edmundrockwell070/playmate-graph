"""Cross-check the Spark leaderboard against its replayable synthetic input."""

import argparse
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[1] / "data" / "out" / "spark_trending"


def verify(root):
    snapshot = json.loads((root / "latest.json").read_text(encoding="utf-8"))
    end_epoch = int(datetime.fromisoformat(snapshot["as_of"]).timestamp())
    counts = defaultdict(lambda: [0, 0, 0])
    for path in (root / "events").glob("tick-*.jsonl"):
        tick_epoch = int(path.stem.split("-")[1]) * 5
        if not end_epoch - 60 <= tick_epoch < end_epoch:
            continue
        with path.open("r", encoding="utf-8") as stream:
            for line in stream:
                event = json.loads(line)
                assert event["event_epoch"] == tick_epoch, path
                bucket = counts[event["appid"]]
                for index, field in enumerate(("simulated_views", "simulated_wishlists",
                                               "simulated_plays")):
                    bucket[index] += event[field]
    assert snapshot["simulation"] is True
    assert snapshot["engine"] == "spark_structured_streaming"
    assert snapshot["covered_games"] == len(counts)
    assert snapshot["simulated_events"] == sum(sum(bucket) for bucket in counts.values())
    ranked = sorted(counts, key=lambda appid: (-(counts[appid][0] + 3 * counts[appid][1]
                                               + 5 * counts[appid][2]), appid))
    for expected_rank, (item, appid) in enumerate(zip(snapshot["items"], ranked), 1):
        assert item["rank"] == expected_rank and item["appid"] == appid
        assert [item["simulated_views"], item["simulated_wishlists"],
                item["simulated_plays"]] == counts[appid]
    return f"OK: Spark batch {snapshot['spark_batch_id']}, {len(counts):,} games, {len(snapshot['items'])} ranked"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    args = parser.parse_args()
    print(verify(args.root))
