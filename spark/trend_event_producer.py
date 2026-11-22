"""Write bounded synthetic game activity to atomic JSONL micro-batch files.

These are demo events, never observations of real players. Each file contains
one five-second bucket for every game in the local cleaned catalog.
"""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "backend"))

from data_source import LocalSource
from trending import SimulatedTrendBoard, TICK_SECONDS, simulated_counts

DEFAULT_ROOT = PROJECT / "data" / "out" / "spark_trending"


def write_tick(games, tick, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"tick-{tick:012d}.jsonl"
    if target.exists():
        return target, False
    temporary = directory / f".{target.name}.{os.getpid()}.tmp"
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            for game in games:
                views, wishlists, plays = simulated_counts(game, tick)
                stream.write(json.dumps({
                    "event_epoch": tick * TICK_SECONDS,
                    "appid": game["appid"],
                    "simulated_views": views,
                    "simulated_wishlists": wishlists,
                    "simulated_plays": plays,
                }, ensure_ascii=False, separators=(",", ":")) + "\n")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target, True


def main():
    parser = argparse.ArgumentParser(description="Generate synthetic activity for the Spark demo")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--batches", type=int, default=120,
                        help="five-second batches before automatically stopping (default: 120)")
    args = parser.parse_args()
    if not 1 <= args.batches <= 720:
        parser.error("--batches must be between 1 and 720")
    games = SimulatedTrendBoard(LocalSource().games).games
    print(f"[producer] {len(games):,} games; synthetic events only", flush=True)
    last_tick = -1
    for index in range(args.batches):
        # Emit the bucket only after its five-second interval has completed.
        tick = max(last_tick + 1, int(time.time() // TICK_SECONDS) - 1)
        path, created = write_tick(games, tick, args.root / "events")
        stamp = datetime.fromtimestamp(tick * TICK_SECONDS, timezone.utc).isoformat()
        print(f"[producer] {index + 1}/{args.batches} {stamp}: "
              f"{path.name} {'written' if created else 'already exists'}", flush=True)
        last_tick = tick
        if index + 1 < args.batches:
            time.sleep(max(0, (tick + 2) * TICK_SECONDS - time.time()))


if __name__ == "__main__":
    main()
