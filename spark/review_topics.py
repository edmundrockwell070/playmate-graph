"""Run the existing per-game LDA on Spark workers and compare with a serial fit."""
import argparse
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import re
from time import perf_counter

from pyspark import StorageLevel
from pyspark.sql import SparkSession, functions as F

from review_batch import publish, storage_path
from review_nlp import topic_analysis


def ordered_rows(rows):
    # The original loader orders by ID hash before fitting. Preserve that order,
    # including its effect on document assignments and representative ties.
    return sorted(rows, key=lambda row: hashlib.sha256(row['recommendationid'].encode()).hexdigest())


def fit_game(rows):
    return [topic_analysis(rows, label) for label in (True, False)]


def compare(expected, actual):
    mismatched = []
    matched_games = 0
    for appid, groups in actual.items():
        before = len(mismatched)
        reference = {group['label']: group for group in expected[appid]}
        for group in groups:
            if reference[group['label']] != group:
                mismatched.append({'appid': appid, 'label': group['label']})
        matched_games += len(mismatched) == before
    total = sum(len(groups) for groups in actual.values())
    return dict(matched_games=matched_games, total_games=len(actual),
                matched_groups=total - len(mismatched), total_groups=total, mismatched_groups=mismatched)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--warehouse', required=True, help='Clean review Parquet directory')
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument('--appids', nargs='+')
    selection.add_argument('--selection', type=Path, help='JSON sample manifest with results containing AppIDs')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--partitions', type=int, default=16)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--benchmark', action='store_true', help='Also fit the same pilot input serially')
    mode.add_argument('--serial-only', action='store_true', help='Stream prepared games through a single driver fit')
    parser.add_argument('--reference', type=Path, help='Directory with existing <appid>.json NLP snapshots')
    args = parser.parse_args()
    ids = args.appids or [
        str(game['appid']) for game in json.loads(args.selection.read_text(encoding='utf-8'))['results']
    ]
    if not ids or args.partitions < 1 or len(ids) != len(set(ids)) or any(not re.fullmatch(r'[0-9]{1,10}', appid) for appid in ids):
        parser.error('Expected positive partition count and distinct Steam AppIDs')
    if args.benchmark and len(ids) > 20:
        parser.error('The serial comparison collects review data and is limited to 20 games')
    references = {}
    if args.reference:
        references = {
            appid: json.loads((args.reference / f'{appid}.json').read_text(encoding='utf-8'))
            for appid in ids
        }

    dependencies = {name: version(name) for name in ('jieba', 'scikit-learn', 'numpy', 'scipy')}
    started = perf_counter()
    spark = SparkSession.builder.appName('PlayMate Steam Review LDA').getOrCreate()
    try:
        spark.sparkContext.setLogLevel('WARN')
        partitions = min(args.partitions, len(ids))
        slots = {appid: index for index, appid in enumerate(ids)}
        source = (spark.read.parquet(storage_path(args.warehouse))
                  .where(F.col('appid').isin(ids))
                  .select('appid', 'recommendationid', 'text', 'voted_up'))
        groups = (source.rdd.map(lambda row: (row.appid, {
            'recommendationid': row.recommendationid, 'text': row.text, 'voted_up': row.voted_up,
        })).groupByKey(partitions, lambda appid: slots[appid]).mapValues(ordered_rows)
                  .persist(StorageLevel.MEMORY_AND_DISK))
        group_sizes = dict(groups.mapValues(len).collect())
        missing = set(ids) - group_sizes.keys()
        if missing:
            raise ValueError(f'No cleaned reviews found for AppIDs: {", ".join(sorted(missing))}')

        prepare_seconds = perf_counter() - started
        serial = serial_seconds = None
        if args.benchmark:
            local_groups = groups.collect()
            serial_started = perf_counter()
            serial = {appid: fit_game(rows) for appid, rows in local_groups}
            serial_seconds = perf_counter() - serial_started

        model_started = perf_counter()
        if args.serial_only:
            serial_seconds = 0
            trained = {}
            for appid, rows in groups.toLocalIterator():
                fit_started = perf_counter()
                trained[appid] = fit_game(rows)
                serial_seconds += perf_counter() - fit_started
        else:
            trained = dict(groups.mapValues(fit_game).collect())
        model_seconds = perf_counter() - model_started
        groups.unpersist()
        models = {appid: dict(analyzed_reviews=group_sizes[appid], topics=trained[appid]) for appid in ids}
        run = dict(
            engine='Apache Spark', spark_version=spark.version, master=spark.sparkContext.master,
            partitions=partitions, dependencies=dependencies, games=len(ids), reviews=sum(group_sizes.values()),
            execution='serial_driver' if args.serial_only else 'spark_workers',
            prepare_seconds=round(prepare_seconds, 3),
        )
        if args.serial_only:
            run['serial_fit_seconds'] = round(serial_seconds, 3)
            run['serial_stage_seconds'] = round(model_seconds, 3)
        else:
            run['spark_fit_seconds'] = round(model_seconds, 3)
        comparison = {}
        if serial is not None:
            run['serial_fit_seconds'] = round(serial_seconds, 3)
            run['fit_speedup'] = round(serial_seconds / model_seconds, 3)
            comparison['serial'] = compare(serial, trained)
        if references:
            previous = compare({appid: item['topics'] for appid, item in references.items()}, trained)
            previous['mismatched_review_counts'] = [
                appid for appid in ids if references[appid]['audit']['analyzed_reviews'] != group_sizes[appid]
            ]
            comparison['published_snapshot'] = previous
        run['seconds_through_validation'] = round(perf_counter() - started, 3)
        publish(args.out, dict(
            schema_version=1, generated_at=datetime.now(timezone.utc).isoformat(),
            run=run, comparison=comparison, games=models,
        ))
        print(json.dumps(dict(run=run, comparison=comparison)), flush=True)
        if any(check['mismatched_groups'] or check.get('mismatched_review_counts') for check in comparison.values()):
            raise RuntimeError('LDA output differs from the reference. See the comparison report.')
    finally:
        spark.stop()


if __name__ == '__main__':
    main()
