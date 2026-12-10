"""Check a complete Spark LDA snapshot against the existing website results and publish it."""
import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile


def verify(snapshot, appids, reference):
    games, run = snapshot['games'], snapshot['run']
    if snapshot['schema_version'] != 1 or run['execution'] != 'spark_workers':
        raise ValueError('Expected a Spark worker snapshot with schema version 1')
    if len(appids) != len(set(appids)) or set(appids) != set(games) or run['games'] != len(appids):
        raise ValueError('Spark output does not cover the sample manifest exactly')

    groups = reviews = insufficient = 0
    mismatches = []
    for appid in appids:
        original = json.loads((reference / f'{appid}.json').read_text(encoding='utf-8'))
        observed = games[appid]
        if observed['analyzed_reviews'] != original['audit']['analyzed_reviews']:
            mismatches.append(f'{appid}: review count')
        if observed['topics'] != original['topics']:
            mismatches.append(f'{appid}: topic groups')
        reviews += observed['analyzed_reviews']
        groups += len(observed['topics'])
        insufficient += sum(group['state'] == 'insufficient' for group in observed['topics'])
    if mismatches:
        raise ValueError('Snapshot differs from the existing result: ' + ', '.join(mismatches))
    if reviews != run['reviews'] or groups != 2 * len(appids):
        raise ValueError('Unexpected review or topic group total')
    return dict(matched_games=len(appids), matched_groups=groups, reviews=reviews, insufficient_groups=insufficient)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', required=True, type=Path)
    parser.add_argument('--selection', required=True, type=Path)
    parser.add_argument('--reference', required=True, type=Path)
    parser.add_argument('--out', type=Path, help='Atomically replace this published snapshot after verification')
    args = parser.parse_args()
    candidate = args.candidate.read_bytes()
    manifest = json.loads(args.selection.read_text(encoding='utf-8'))
    result = verify(json.loads(candidate), [str(game['appid']) for game in manifest['results']], args.reference)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(dir=args.out.parent, delete=False) as file:
                temporary = Path(file.name)
                file.write(candidate)
            temporary.replace(args.out)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
