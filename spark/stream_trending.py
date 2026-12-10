"""Rank completed Steam polls and build player-count histories with Spark."""

import argparse
import json
from pathlib import Path
import sys
import time

from pyspark.sql import SparkSession, Window, functions as F, types as T

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "backend"))

from data_source import LocalSource
from spark_trending import DATA_KIND, DEFAULT_ROOT, ENGINE, HISTORY_ROUNDS, SOURCE, publish_json, utc_at

SCHEMA = T.StructType([
    T.StructField("source", T.StringType(), False),
    T.StructField("batch_epoch", T.LongType(), False),
    T.StructField("scope", T.StringType(), False),
    T.StructField("interval_seconds", T.IntegerType(), False),
    T.StructField("scheduled_games", T.IntegerType(), False),
    T.StructField("samples", T.ArrayType(T.StructType([
        T.StructField("appid", T.StringType(), False),
        T.StructField("players", T.LongType(), False),
        T.StructField("observed_at", T.LongType(), False),
    ])), False),
])


def recent_files(directory, latest):
    files = []
    for path in directory.glob("players-*.jsonl"):
        stamp = path.stem.removeprefix("players-")
        if stamp.isascii() and stamp.isdigit() and int(stamp) <= latest:
            files.append((int(stamp), str(path)))
    return [path for _, path in sorted(files)[-HISTORY_ROUNDS:]]


def poll_stats(row):
    return {"checked_at": utc_at(row.batch_epoch / 1000),
            "scheduled_games": row.scheduled_games, "covered_games": row.covered,
            "failed_games": row.scheduled_games - row.covered}


def previous_complete_epoch(directory, before, scope):
    """Recover an old complete round when starting without a saved board."""
    for path in sorted(directory.glob("players-*.jsonl"), reverse=True):
        try:
            epoch = int(path.stem.removeprefix("players-"))
            if epoch >= before:
                continue
            poll = json.loads(path.read_text(encoding="utf-8"))
            if (poll["source"] == SOURCE and poll["scope"] == scope
                    and len(poll["samples"]) == poll["scheduled_games"] > 0):
                return epoch
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def make_publisher(spark, directory, output, mirror, names):
    searched_scopes = set()
    def read_history(end):
        history = spark.read.schema(SCHEMA).json(recent_files(directory, end))
        meta = (history.where(F.col("source") == SOURCE)
                .select("batch_epoch", "scope", "interval_seconds", "scheduled_games",
                        F.size("samples").alias("covered"))
                .orderBy(F.desc("batch_epoch")).collect())
        return history, meta

    def publish(batch_df, batch_id):
        latest = batch_df.where(F.col("source") == SOURCE).agg(F.max("batch_epoch")).first()[0]
        if latest is None:
            return
        previous_snapshot = {}
        try:
            previous_snapshot = json.loads(output.read_text(encoding="utf-8"))
            if (isinstance(previous_snapshot, dict) and previous_snapshot.get("source") == SOURCE
                    and previous_snapshot["latest_poll_id"] > latest):
                return
        except (OSError, ValueError, KeyError, TypeError):
            pass
        history, meta = read_history(latest)
        if not meta or meta[0].batch_epoch != latest:
            raise RuntimeError("Completed Steam poll is missing from its replay directory.")
        attempt = meta[0]
        successful = [row for row in meta if row.scope == attempt.scope and row.covered > 0]
        complete = [row for row in successful if row.covered == row.scheduled_games]
        prior = previous_snapshot if isinstance(previous_snapshot, dict) else {}
        keep_complete = (
            prior.get("scope") == attempt.scope and prior.get("source") == SOURCE
            and (prior.get("coverage") or {}).get("failed_games") == 0
            and prior.get("display_poll_id") is not None
            and (not complete or prior["display_poll_id"] == complete[0].batch_epoch)
        )
        if not complete and not keep_complete and attempt.scope not in searched_scopes:
            searched_scopes.add(attempt.scope)
            earlier_epoch = previous_complete_epoch(directory, meta[-1].batch_epoch, attempt.scope)
            if earlier_epoch is not None:
                _, earlier = read_history(earlier_epoch)
                complete = [earlier[0]]
        # Keep one coherent board per monitoring scope through an upstream outage.
        current = None if keep_complete else (complete or successful or [None])[0]
        items = []
        if current is not None:
            if current.batch_epoch != latest:
                history, earlier = read_history(current.batch_epoch)
                complete = [row for row in earlier if row.scope == current.scope
                            and row.covered == row.scheduled_games and row.covered > 0]
            # Comparing incomplete rounds would turn missing games into artificial rank gains.
            previous = complete[1] if len(complete) > 1 and current == complete[0] else None
            epochs = [current.batch_epoch]
            if previous is not None:
                epochs.append(previous.batch_epoch)
            points = (history.where((F.col("source") == SOURCE) & (F.col("scope") == attempt.scope)
                                    & (F.col("batch_epoch") <= current.batch_epoch))
                      .select("batch_epoch", F.explode("samples").alias("sample"))
                      .select("batch_epoch", "sample.*"))
            ranks = (points.where(F.col("batch_epoch").isin(epochs))
                     .withColumn("rank", F.row_number().over(
                         Window.partitionBy("batch_epoch")
                         .orderBy(F.desc("players"), F.col("appid").cast("long"))))
                     .where((F.col("batch_epoch") != current.batch_epoch) | (F.col("rank") <= 50))
                     .collect())
            old_ranks = {row.appid: row.rank for row in ranks if row.batch_epoch != current.batch_epoch}
            leaders = sorted((row for row in ranks if row.batch_epoch == current.batch_epoch),
                             key=lambda row: row.rank)
            histories = {
                row.appid: [{"at": utc_at(point.observed_at), "players": point.players}
                            for point in row.trend]
                for row in (
                    points.where(F.col("appid").isin([row.appid for row in leaders]))
                    .groupBy("appid").agg(F.sort_array(F.collect_list(
                        F.struct("batch_epoch", "observed_at", "players"))).alias("trend")).collect())
            }
            for row in leaders:
                old_rank = old_ranks.get(row.appid)
                items.append({"rank": row.rank, "previous_rank": old_rank,
                              "rank_change": old_rank - row.rank if old_rank is not None else None,
                              "appid": row.appid, "name": names.get(row.appid, f"Steam AppID {row.appid}"),
                              "catalog_game": row.appid in names,
                              "players": row.players, "observed_at": utc_at(row.observed_at),
                              "trend": histories[row.appid]})

        if keep_complete:
            displayed, as_of, coverage, items = (
                prior["display_poll_id"], prior["as_of"], prior["coverage"], prior["items"])
        elif current is not None:
            displayed, as_of, coverage = (
                current.batch_epoch, utc_at(current.batch_epoch / 1000), poll_stats(current))
        else:
            displayed = as_of = coverage = None
        snapshot = {
            "schema_version": 1, "source": SOURCE, "data_kind": DATA_KIND, "engine": ENGINE,
            "as_of": as_of, "scope": attempt.scope, "display_poll_id": displayed,
            "latest_attempt": poll_stats(attempt),
            "coverage": coverage,
            "latest_poll_id": latest, "interval_seconds": attempt.interval_seconds,
            "spark_batch_id": batch_id, "items": items,
        }
        if mirror is not None and mirror != output:
            publish_json(mirror, snapshot)
        publish_json(output, snapshot)
        print(f"[spark-steam] poll={latest} covered={attempt.covered}/{attempt.scheduled_games} "
              f"latency={time.time() - latest / 1000:.1f}s", flush=True)
    return publish


def main():
    parser = argparse.ArgumentParser(description="Compute the Steam online board with Structured Streaming")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--publish-to", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    directory = root / "polls"
    directory.mkdir(parents=True, exist_ok=True)
    names = {appid: game.get("name") or appid for appid, game in LocalSource().games.items()}
    spark = (SparkSession.builder.appName("PlayMate Steam Player Counts")
             .config("spark.sql.shuffle.partitions", "2")
             .config("spark.sql.session.timeZone", "UTC")
             .config("spark.hadoop.fs.defaultFS", "file:///")
             .getOrCreate())
    spark.sparkContext.setLogLevel("WARN")
    source = (spark.readStream.schema(SCHEMA).option("maxFilesPerTrigger", 10)
              .json(str(directory)))
    mirror = args.publish_to.resolve() if args.publish_to is not None else None
    query = (source.writeStream.outputMode("append")
             .foreachBatch(make_publisher(spark, directory, root / "latest.json", mirror, names))
             .option("checkpointLocation", str(root / "checkpoint"))
             .trigger(processingTime="10 seconds").start())
    try:
        query.awaitTermination()
    finally:
        query.stop()
        spark.stop()


if __name__ == "__main__":
    main()
