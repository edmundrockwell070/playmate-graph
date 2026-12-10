"""Compare a published Steam leaderboard with its replayable poll files."""

import argparse
from datetime import datetime
import json
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[1] / "data/out/steam_trending"


def verify(root):
    snapshot = json.loads((root / "latest.json").read_text(encoding="utf-8"))
    polls = sorted(path for path in (root / "polls").glob("players-*.jsonl")
                   if int(path.stem.split("-")[1]) <= snapshot["latest_poll_id"])
    rounds = [json.loads(path.read_text(encoding="utf-8")) for path in polls[-12:]]
    assert snapshot["source"] == "steam_web_api"
    assert snapshot["engine"] == "spark_structured_streaming"
    assert rounds[-1]["batch_epoch"] == snapshot["latest_poll_id"]
    latest = rounds[-1]
    assert snapshot["latest_attempt"]["covered_games"] == len(latest["samples"])
    valid = [poll for poll in rounds if poll["scope"] == latest["scope"] and poll["samples"]]
    complete = [poll for poll in valid if len(poll["samples"]) == poll["scheduled_games"]]
    displayed = snapshot.get("display_poll_id")
    if displayed is None:
        assert not valid
        assert snapshot["as_of"] is None and not snapshot["items"]
        return "OK: no successful observations in recent polls"

    def rank(poll):
        return sorted(poll["samples"], key=lambda sample: (-sample["players"], int(sample["appid"])))

    context_paths = [path for path in polls if int(path.stem.split("-")[1]) <= displayed][-12:]
    context = [json.loads(path.read_text(encoding="utf-8")) for path in context_paths]
    current = context[-1]
    assert current["batch_epoch"] == displayed and current["scope"] == latest["scope"]
    if complete:
        assert current == complete[-1]
    elif not snapshot["coverage"]["failed_games"]:
        assert len(current["samples"]) == current["scheduled_games"]
    else:
        assert current == valid[-1]
    expected = rank(current)[:50]
    valid = [poll for poll in context if poll["scope"] == current["scope"] and poll["samples"]]
    complete = [poll for poll in valid if len(poll["samples"]) == poll["scheduled_games"]]
    prior_rank = {}
    if len(complete) >= 2 and current == complete[-1]:
        prior_rank = {sample["appid"]: i for i, sample in enumerate(rank(complete[-2]), 1)}
    assert int(datetime.fromisoformat(snapshot["as_of"]).timestamp()) == current["batch_epoch"] // 1000
    assert len(snapshot["items"]) == len(expected)
    assert snapshot["coverage"]["covered_games"] == len(current["samples"])
    for rank_number, (item, sample) in enumerate(zip(snapshot["items"], expected), 1):
        appid = item["appid"]
        assert (item["rank"], appid, item["players"]) == (rank_number, sample["appid"], sample["players"])
        assert item["previous_rank"] == prior_rank.get(appid)
        assert item["rank_change"] == (prior_rank[appid] - rank_number if appid in prior_rank else None)
        expected_trend = [(row["observed_at"], row["players"]) for poll in valid
                          if poll["batch_epoch"] <= current["batch_epoch"]
                          for row in poll["samples"] if row["appid"] == appid]
        actual_trend = [(int(datetime.fromisoformat(row["at"]).timestamp()), row["players"])
                        for row in item["trend"]]
        assert actual_trend == expected_trend
    return f"OK: ranked {len(expected)} games, {len(valid)} successful rounds checked"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    args = parser.parse_args()
    print(verify(args.root))
