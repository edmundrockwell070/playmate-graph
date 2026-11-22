"""Spark 3.5 Structured Streaming demo for synthetic game activity.

The file source is replayable; Spark owns the event-time window state and
checkpoint. Only the bounded Top 50 snapshot is published to the website.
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
from pyspark import StorageLevel
from pyspark.sql import SparkSession, functions as F, types as T

DEFAULT_ROOT = PROJECT / "data" / "out" / "spark_trending"
SCHEMA = T.StructType([
    T.StructField("event_epoch", T.LongType(), False),
    T.StructField("appid", T.StringType(), False),
    T.StructField("simulated_views", T.LongType(), False),
    T.StructField("simulated_wishlists", T.LongType(), False),
    T.StructField("simulated_plays", T.LongType(), False),
])


def read_previous(path):
    try:
        with path.open("r", encoding="utf-8") as stream:
            result = json.load(stream)
        return result if result.get("engine") == "spark_structured_streaming" else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def publish_snapshot(path, snapshot):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(snapshot, stream, ensure_ascii=False, separators=(",", ":"))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def make_publisher(output, game_info):
    """Return a foreachBatch callback; all counts passed here came from Spark."""
    def publish(batch_df, batch_id):
        batch_df.persist(StorageLevel.MEMORY_AND_DISK)
        try:
            newest_end_epoch = batch_df.select(
                F.max(F.unix_seconds(F.col("window.end")))).first()[0]
            if newest_end_epoch is None:
                return
            # A tick at T contributes to windows ending T+5 through T+60.
            # The window ending T+5 represents the latest 60-second history.
            target_end_epoch = newest_end_epoch - 55
            window_df = batch_df.where(
                F.col("window.end") == F.timestamp_seconds(F.lit(target_end_epoch)))
            totals = window_df.agg(
                F.count("appid").alias("games"),
                F.sum("simulated_views").alias("views"),
                F.sum("simulated_wishlists").alias("wishlists"),
                F.sum("simulated_plays").alias("plays"),
            ).first()
            if not totals["games"]:
                return
            rows = (window_df
                    .withColumn("heat", F.col("simulated_views")
                                + 3 * F.col("simulated_wishlists")
                                + 5 * F.col("simulated_plays"))
                    .orderBy(F.desc("heat"), F.asc("appid"))
                    .limit(50).collect())
            as_of = datetime.fromtimestamp(target_end_epoch, timezone.utc).isoformat()
            previous = read_previous(output)
            if previous.get("as_of", "") >= as_of:
                return  # Replayed or older micro-batch: keep the published result.
            previous_items = {item["appid"]: item for item in previous.get("items", [])}
            items = []
            for rank, row in enumerate(rows, 1):
                info = game_info.get(row["appid"], {})
                old = previous_items.get(row["appid"], {})
                old_rank = old.get("rank")
                heat = int(row["heat"])
                items.append({
                    "rank": rank,
                    "previous_rank": old_rank,
                    "rank_change": old_rank - rank if old_rank else 0,
                    "appid": row["appid"],
                    "name": info.get("name", row["appid"]),
                    "baseline_ccu": int(info.get("ccu") or 0),
                    "heat": heat,
                    "simulated_views": int(row["simulated_views"]),
                    "simulated_wishlists": int(row["simulated_wishlists"]),
                    "simulated_plays": int(row["simulated_plays"]),
                    "trend": (old.get("trend", []) + [heat])[-12:],
                })
            snapshot = {
                "simulation": True,
                "engine": "spark_structured_streaming",
                "as_of": as_of,
                "published_at": datetime.now(timezone.utc).isoformat(),
                "spark_batch_id": batch_id,
                "tick_seconds": 10,
                "event_tick_seconds": 5,
                "window_seconds": 60,
                "watermark_seconds": 15,
                "covered_games": int(totals["games"]),
                "simulated_events": int(totals["views"] or 0)
                                    + int(totals["wishlists"] or 0)
                                    + int(totals["plays"] or 0),
                "score_weights": {"view": 1, "wishlist": 3, "play": 5},
                "items": items,
            }
            publish_snapshot(output, snapshot)
            lag = round(time.time() - target_end_epoch, 1)
            print(f"[spark-trending] batch={batch_id} window_end={as_of} "
                  f"games={totals['games']} lag={lag}s", flush=True)
        finally:
            batch_df.unpersist()

    return publish


def main():
    parser = argparse.ArgumentParser(description="Compute the simulated heat board with Spark")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    args = parser.parse_args()
    root = args.root.resolve()
    (root / "events").mkdir(parents=True, exist_ok=True)
    game_info = LocalSource().games
    spark = (SparkSession.builder.appName("PlayMate Simulated Trend Stream")
             .master("local[2]")
             .config("spark.sql.shuffle.partitions", "2")
             .config("spark.sql.session.timeZone", "UTC")
             .getOrCreate())
    spark.sparkContext.setLogLevel("WARN")
    stream = (spark.readStream.schema(SCHEMA)
              .option("maxFilesPerTrigger", 4)
              .json(str(root / "events"))
              .withColumn("event_time", F.timestamp_seconds("event_epoch"))
              .withWatermark("event_time", "15 seconds"))
    windows = (stream.groupBy(F.window("event_time", "60 seconds", "5 seconds"), "appid")
               .agg(F.sum("simulated_views").alias("simulated_views"),
                    F.sum("simulated_wishlists").alias("simulated_wishlists"),
                    F.sum("simulated_plays").alias("simulated_plays")))
    print(f"[spark-trending] source={root / 'events'} checkpoint={root / 'checkpoint'}", flush=True)
    query = (windows.writeStream.outputMode("update")
             .foreachBatch(make_publisher(root / "latest.json", game_info))
             .option("checkpointLocation", str(root / "checkpoint"))
             .trigger(processingTime="10 seconds")
             .start())
    try:
        query.awaitTermination()
    finally:
        query.stop()
        spark.stop()


if __name__ == "__main__":
    main()
