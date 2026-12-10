"""Retrain the per-game LDA locally against the published Steam review sample."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import random
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'hadoop'))
from review_nlp import prepare_rows, topic_analysis

OUTPUT = ROOT / 'data/out/review_spark'
SOURCE = ROOT / 'data/reviews/expanded-2026-11-14'
EVALUATION_SEED = 20261130


def summarize(appid, baseline, sample_size, topic_count_offset, dictionary=None):
    with (SOURCE / f'{appid}.jsonl').open(encoding='utf-8') as source:
        rows, _, _ = prepare_rows(source, 2000, appid)
    if len(rows) != baseline['analyzed_reviews']:
        raise ValueError(f'{appid}: cleaned review count differs from baseline')

    segmenter = None
    if dictionary is not None:
        import jieba

        tokenizer = jieba.Tokenizer()
        tokenizer.tmp_dir = str(ROOT / '.nlp-cache')
        tokenizer.load_userdict(str(dictionary))
        segmenter = tokenizer.lcut

    candidate = []
    pairs = []
    rng = random.Random(f'{EVALUATION_SEED}:{appid}')
    for recommended, reference in zip((True, False), baseline['topics'], strict=True):
        after = {} if sample_size else None
        new = topic_analysis(rows, recommended, topic_count_offset=topic_count_offset,
                             assignments=after, segmenter=segmenter)
        if any(new[key] != reference[key] for key in ('label', 'state', 'eligible_reviews')):
            raise ValueError(f'{appid}: group or input differs from baseline')
        candidate.append(new)
        if not sample_size or reference['state'] != 'complete':
            continue

        before = {}
        if topic_analysis(rows, recommended, assignments=before) != reference:
            raise ValueError(f'{appid}: baseline model could not be reproduced')
        if len(before) != reference['assigned_reviews'] or len(after) != new['assigned_reviews']:
            raise ValueError(f'{appid}: assignment counts do not match the topic outputs')
        eligible = [row for row in rows if row['voted_up'] is recommended and len(row['text']) >= 10]
        for row in rng.sample(eligible, min(sample_size, len(eligible))):
            review_id = row['recommendationid']
            versions = [('baseline', before.get(review_id)), ('candidate', after.get(review_id))]
            rng.shuffle(versions)
            pairs.append(dict(appid=appid, group=reference['label'], review_id=review_id,
                              text=row['text'], labels=dict(zip(('A', 'B'), versions))))
    return appid, dict(analyzed_reviews=len(rows), topics=candidate), pairs


def write_json(path, payload):
    temporary = path.with_suffix('.tmp')
    try:
        with temporary.open('w', encoding='utf-8') as file:
            json.dump(payload, file, ensure_ascii=False, separators=(',', ':'))
            file.write('\n')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_evaluation(output, pairs):
    lines = ['# LDA 主题评审', '', '逐条判断 A、B 能否概括评论主旨。'
             '每个标题分别记为贴切或不贴切。未归组的一栏按不贴切计入分母。', '']
    key = []
    for number, pair in enumerate(pairs, 1):
        label_a, label_b = (pair['labels'][key][1] for key in ('A', 'B'))
        lines.extend([f"## {number}　Steam 评论 {pair['review_id']}", '', pair['text'], '',
                      f"- A　{label_a or '未归组'}", f"- B　{label_b or '未归组'}", ''])
        key.append(dict(number=number, **pair))
    (output / 'evaluation.md').write_text('\n'.join(lines), encoding='utf-8')
    write_json(output / 'evaluation_key.json', key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--appids', nargs='+', help='Limit training to these published games')
    parser.add_argument('--sample-per-group', type=int, default=0,
                        help='Create an evaluation set and verify the baseline fit for sampled groups')
    parser.add_argument('--workers', type=int, default=4)
    experiment = parser.add_mutually_exclusive_group()
    experiment.add_argument('--dictionary', type=Path,
                            help='Test a UTF-8 jieba user dictionary with the original topic-count rule')
    experiment.add_argument('--topic-count-offset', type=int, choices=(-1, 1),
                            help='Change K by one (default: +1), with a minimum of two topics')
    parser.add_argument('--out', type=Path, required=True, help='A new directory for experiment results')
    args = parser.parse_args()
    if args.workers < 1 or args.sample_per_group < 0:
        parser.error('Use positive worker counts and nonnegative sample counts')
    if args.dictionary is not None and not args.dictionary.is_file():
        parser.error('The jieba user dictionary must be an existing UTF-8 file')
    offset = 0 if args.dictionary else (args.topic_count_offset or 1)

    snapshot = json.loads((OUTPUT / 'topics.json').read_text(encoding='utf-8'))
    baseline = snapshot['games']
    ids = args.appids or list(baseline)
    if len(set(ids)) != len(ids) or set(ids) - baseline.keys():
        parser.error('AppIDs must be distinct and present in the published snapshot')
    if args.out.exists():
        parser.error('Choose a new experiment directory')
    for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'BLIS_NUM_THREADS'):
        os.environ[name] = '1'

    args.out.mkdir(parents=True)
    started = perf_counter()
    games = {}
    pairs = []
    worker = partial(summarize, sample_size=args.sample_per_group,
                     topic_count_offset=offset, dictionary=args.dictionary)
    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        for index, (appid, game, game_pairs) in enumerate(
            executor.map(worker, ids, (baseline[appid] for appid in ids)), 1
        ):
            games[appid] = game
            pairs.extend(game_pairs)
            if index == 1 or index % 25 == 0 or index == len(ids):
                print(f'{index}/{len(ids)} games fitted ({perf_counter() - started:.1f}s)', flush=True)
    write_json(args.out / 'candidate.json', dict(
        schema_version=1,
        run=dict(topic_count_offset=offset, games=len(games), sample_seed=EVALUATION_SEED,
                 dictionary=args.dictionary.name if args.dictionary else None,
                 dictionary_sha256=sha256(args.dictionary.read_bytes()).hexdigest() if args.dictionary else None,
                 seconds=round(perf_counter() - started, 2),
                 dependencies={name: version(name) for name in ('jieba', 'scikit-learn', 'numpy', 'scipy')}),
        games=games,
    ))
    if pairs:
        write_evaluation(args.out, pairs)


if __name__ == '__main__':
    main()
