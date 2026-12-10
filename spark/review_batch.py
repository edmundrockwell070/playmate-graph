"""Build the fixed Steam review sample warehouse and its website snapshot."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from time import perf_counter

from pyspark import StorageLevel
from pyspark.sql import SparkSession, functions as F

from review_nlp import ASPECTS, candidates, prepare_rows


def analyze_file(item, limit):
    path, contents = item
    appid = path.rsplit('/', 1)[-1].removesuffix('.jsonl')
    rows, audit, input_rows = prepare_rows(contents.split('\n'), limit, expected_appid=appid)
    reviews = []
    for row in rows:
        clauses, _ = candidates(row['text'])
        reviews.append((
            appid, row['recommendationid'], row['language'],
            row.get('voted_up') if type(row.get('voted_up')) is bool else None,
            row['text'], sorted({item['aspect'] for item in clauses}), len(clauses),
        ))
    return (appid, input_rows, *audit.values()), reviews


def count_when(condition):
    return F.count(F.when(condition, 1))


def summarize(audit, cleaned):
    recommended = F.col('voted_up') == F.lit(True)
    not_recommended = F.col('voted_up') == F.lit(False)
    stats = cleaned.groupBy('appid').agg(
        count_when(F.col('language') == 'schinese').alias('schinese'),
        count_when(F.col('language') == 'tchinese').alias('tchinese'),
        count_when(recommended).alias('recommended'),
        count_when(not_recommended).alias('not_recommended'),
        count_when(F.col('voted_up').isNull()).alias('unknown_recommendation'),
        F.sum('candidate_clauses').alias('candidate_clauses'),
        count_when(F.col('candidate_clauses') > 0).alias('reviews_with_candidates'),
        *(
            count_when(F.array_contains('aspects', aspect) & condition).alias(f'{aspect}_{label}')
            for aspect in ASPECTS
            for label, condition in (
                ('recommended', recommended),
                ('not_recommended', not_recommended),
                ('unknown', F.col('voted_up').isNull()),
            )
        ),
    )
    return audit.join(stats, 'appid', 'left').fillna(0).collect()


def publish(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, encoding='utf-8', mode='w', delete=False) as file:
        temporary = Path(file.name)
        json.dump(payload, file, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        file.write('\n')
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def storage_path(value):
    if '://' in value or value.startswith('file:'):
        return value.rstrip('/')
    return 'file://' + Path(value).resolve().as_posix()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--selection', type=Path, required=True)
    parser.add_argument('--input', required=True, help='Directory with one <appid>.jsonl per game, on local FS or HDFS')
    parser.add_argument('--warehouse', required=True, help='New local FS or HDFS directory for this run')
    parser.add_argument('--summary', type=Path, required=True, help='Local JSON snapshot path')
    parser.add_argument('--partitions', type=int, default=16)
    parser.add_argument('--limit', type=int, default=2000, help='Maximum cleaned reviews per game')
    parser.add_argument('--games', type=int, help='Take the first N games for a small verification run')
    args = parser.parse_args()
    if args.partitions < 1 or args.limit < 1 or (args.games is not None and args.games < 1):
        parser.error('Partition, review and game counts must be positive')
    selection = json.loads(args.selection.read_text(encoding='utf-8'))['results'][:args.games]
    ids = [str(game['appid']) for game in selection]
    if not ids or len(ids) != len(set(ids)) or any(not re.fullmatch(r'[0-9]{1,10}', appid) for appid in ids):
        parser.error('Expected a nonempty selection of distinct Steam AppIDs')

    started = perf_counter()
    spark = (SparkSession.builder.appName('PlayMate Steam Review Batch')
             .config('spark.sql.shuffle.partitions', args.partitions).getOrCreate())
    try:
        context = spark.sparkContext
        context.setLogLevel('WARN')
        input_path = storage_path(args.input)
        paths = ','.join(f"{input_path}/{appid}.jsonl" for appid in ids)
        files = context.wholeTextFiles(paths, minPartitions=args.partitions)
        limit = args.limit
        prepared = files.map(lambda item: analyze_file(item, limit)).persist(StorageLevel.DISK_ONLY)
        audit = spark.createDataFrame(
            prepared.keys(),
            'appid string, input_rows long, raw_unique_ids long, unique_nonempty_texts long, analyzed_reviews long',
        )
        cleaned = spark.createDataFrame(
            prepared.values().flatMap(iter),
            'appid string, recommendationid string, language string, voted_up boolean, text string, '
            'aspects array<string>, candidate_clauses int',
        ).persist(StorageLevel.DISK_ONLY)
        stats = summarize(audit, cleaned)
        if sorted(row.appid for row in stats) != sorted(ids):
            raise ValueError('Spark input did not contain exactly one source file for each selected game')
        totals = Counter()
        games = {}
        names = {str(game['appid']): game.get('name') for game in selection}
        for row in sorted(stats, key=lambda record: int(record.appid)):
            game = row.asDict()
            appid = game.pop('appid')
            aspects = {}
            for aspect in ASPECTS:
                aspects[aspect] = {
                    label: game.pop(f'{aspect}_{label}') for label in ('recommended', 'not_recommended', 'unknown')
                }
            if game['schinese'] + game['tchinese'] != game['analyzed_reviews']:
                raise ValueError(f'Cleaned row totals do not match for {appid}')
            totals.update(game)
            games[appid] = dict(game, name=names[appid], aspects=aspects)

        warehouse = storage_path(args.warehouse)
        (cleaned.withColumn('bucket', F.pmod(F.xxhash64('appid'), F.lit(args.partitions)))
         .repartition(args.partitions, 'bucket')
         .sortWithinPartitions('appid', 'recommendationid')
         .write.partitionBy('bucket').parquet(warehouse))
        run = dict(
            engine='Apache Spark', spark_version=spark.version, master=context.master,
            elapsed_seconds=round(perf_counter() - started, 2),
            input_partitions=files.getNumPartitions(), shuffle_partitions=args.partitions,
            limit_per_game=limit, selection=args.selection.name,
        )
        snapshot = dict(
            schema_version=1, generated_at=datetime.now(timezone.utc).isoformat(), run=run,
            totals=dict(totals, games=len(games)), aspects={key: label for key, (label, _) in ASPECTS.items()},
            games=games,
        )
        publish(args.summary, snapshot)
        print(json.dumps(dict(run=run, totals=snapshot['totals']), ensure_ascii=False), flush=True)
    finally:
        spark.stop()


if __name__ == '__main__':
    main()
