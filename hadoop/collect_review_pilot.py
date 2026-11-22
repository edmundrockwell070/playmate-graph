"""Collect bounded recent Chinese review samples for pilot or catalog games.
Resume from saved cursors. Do not collect identities or send authentication.
"""
import argparse
import json
from pathlib import Path
import time
from datetime import datetime, timezone, timedelta
import requests
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from review_protocol import review_page
from email.utils import parsedate_to_datetime

ROOT = Path(__file__).resolve().parents[1]
TZ = timezone(timedelta(hours=8))
GAMES = [(252490, 'Rust'), (413150, 'Stardew Valley'), (730, 'Counter-Strike 2'),
         (1091500, 'Cyberpunk 2077'), (289070, 'Civilization VI')]


def now():
    return datetime.now(TZ).isoformat(timespec='seconds')


def write_json(path, value):
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def select_games(counts_path, limit):
    if counts_path is None:
        return GAMES
    selection = json.loads(counts_path.read_text(encoding='utf-8'))
    results = selection['results']
    # Include failed count queries too; a failed query is not a zero review count.
    ordered = results if selection.get('preserve_order') else sorted(results, key=lambda r: (-r.get('chinese_reviews', -1), int(r['appid'])))
    unique = {}
    for game in ordered:
        unique.setdefault(int(game['appid']), game['name'])
    return list(unique.items())[:limit]


def retry_deadline(value):
    try:
        return (datetime.now(timezone.utc) + timedelta(seconds=max(0, int(value)))).isoformat()
    except (ValueError, TypeError):
        try:
            return parsedate_to_datetime(value).astimezone(timezone.utc).isoformat()
        except (ValueError, TypeError, OverflowError):
            return (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()



def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--date', default=datetime.now(TZ).strftime('%Y-%m-%d'))
    parser.add_argument('--proxy', default='http://127.0.0.1:7890')
    parser.add_argument('--counts-file', type=Path)
    parser.add_argument('--games-limit', type=int, default=50)
    parser.add_argument('--per-game', type=int, default=500)
    parser.add_argument('--batch', default='pilot', choices=['pilot','expanded'])
    parser.add_argument('--languages', nargs='+', choices=['schinese','tchinese'], default=['schinese'])
    parser.add_argument('--interval', type=float, default=5.0, help='Minimum delay after each response, seconds (>=5)')
    args = parser.parse_args()
    if not 1 <= args.per_game <= 10000 or not 1 <= args.games_limit <= 3758:
        parser.error('per-game must be 1..10000 and games-limit 1..3758')
    if not 5 <= args.interval <= 3600:
        parser.error('interval must be 5..3600 seconds')
    if args.batch == 'expanded' and args.counts_file is None:
        parser.error('expanded batch requires --counts-file')
    datetime.strptime(args.date, '%Y-%m-%d')
    out = ROOT / 'data/reviews' / (args.batch + '-' + args.date)
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / 'manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path.exists() else {
        'started_at': now(), 'language': args.languages[0], 'languages': args.languages,
        'endpoint': 'IUserReviewsService/GetAppReviews/v1', 'games': {}, 'requests': []}
    if manifest.get('languages', [manifest.get('language')]) != args.languages:
        parser.error('Existing batch uses different languages; use a new date/batch')
    if manifest.get('retry_not_before') and datetime.fromisoformat(manifest['retry_not_before']) > datetime.now(timezone.utc):
        parser.error('Collection cooldown is active until '+manifest['retry_not_before'])
    manifest.pop('stop_reason', None)
    manifest.pop('finished_at', None)
    manifest.pop('halted_on_http', None)
    manifest['halted'] = False
    games = select_games(args.counts_file, args.games_limit)
    manifest.update(target_per_game=args.per_game, expected_games=len(games), languages=args.languages, interval_seconds=args.interval,
                    sampling=f'most recent up to {args.per_game} per game; convenience sample',
                    selection=(json.loads(args.counts_file.read_text(encoding='utf-8')).get('selection','Chinese review count descending from historical count snapshot') if args.counts_file else 'five pilot games'),
                    selected_games=[{'appid':a,'name':n} for a,n in games])
    write_json(manifest_path, manifest)
    session = requests.Session()
    session.trust_env = False
    if args.proxy:
        session.proxies = {'http': args.proxy, 'https': args.proxy}
    session.headers['User-Agent'] = 'PlayMate-Graph-Research-Pilot/1.0'
    halted = False
    consecutive_failures = 0
    for index, (appid, name) in enumerate(games, 1):
        state = manifest['games'].setdefault(str(appid), {'name': name, 'cursor': '*', 'pages': 0})
        path = out / f'{appid}.jsonl'
        rows = {r['recommendationid']: r for r in
                (json.loads(line) for line in path.read_text(encoding='utf-8').split('\n') if line.strip())} if path.exists() else {}
        state['count'] = len(rows)
        if state.get('exhausted'):
            continue
        previous_cursors = set()
        # Guard against repeated pages, including after a restart.
        for _ in range(args.per_game//50+5):
            if len(rows) >= args.per_game or halted:
                break
            cursor = state['cursor']
            params = {'appid': appid, 'filter': 1, 'languages': args.languages, 'purchase_type': 1,
                      'review_type': 0, 'num_per_page': min(100, args.per_game-len(rows)), 'cursor': cursor,
                      'filter_offtopic_activity': True}
            data = None
            for attempt in range(3):
                time.sleep(max(args.interval, 10 * attempt))
                event = {'appid': appid, 'at': now(), 'attempt': attempt+1}
                try:
                    response = session.get('https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/',
                                           params={'input_json': json.dumps(params)}, timeout=(8, 18))
                    event['status'] = response.status_code
                    if response.status_code in (401, 403, 429):
                        event['retry_after'] = response.headers.get('Retry-After')
                        halted = True
                        manifest['stop_reason'] = 'HTTP '+str(response.status_code)
                        if response.status_code == 429:
                            manifest['retry_not_before'] = retry_deadline(event['retry_after'])
                    response.raise_for_status()
                    raw = response.json()
                    data, accepted, excluded = review_page(raw, response.headers, args.languages)
                    event['returned'] = len(data['reviews'])
                    event['accepted'] = len(accepted)
                    if excluded:
                        event['excluded_languages'] = excluded
                except Exception as exc:
                    event['error'] = type(exc).__name__ + ': ' + str(exc)[:250]
                    data = None
                manifest['requests'].append(event)
                write_json(manifest_path, manifest)
                if data is not None or halted:
                    break
            if data is None:
                state['last_error'] = event.get('error')
                consecutive_failures += 1
                if consecutive_failures >= 5:
                    halted = True
                    manifest['stop_reason'] = 'Five consecutive failed games'
                    manifest['retry_not_before'] = (datetime.now(timezone.utc)+timedelta(minutes=30)).isoformat()
                break
            consecutive_failures = 0
            if cursor == '*':
                state['query_summary'] = data.get('query_summary')
                state['total_matching'] = data.get('total_matching')
            before = len(rows)
            for review in accepted:
                rid = str(review['recommendationid'])
                kept = {k: review.get(k) for k in ('language','review','voted_up','timestamp_created',
                        'timestamp_updated','votes_up','votes_funny','steam_purchase','received_for_free',
                        'written_during_early_access')}
                kept.update(appid=appid, recommendationid=rid, collected_at=now(),
                            playtime_at_review=review.get('author', {}).get('playtime_at_review'))
                rows[rid] = kept
            next_cursor = data.get('cursor')
            state.update(pages=state['pages']+1, count=len(rows), last_success=now())
            state.pop('last_error', None)
            # Data is committed before the checkpoint. Re-reading a page on a crash is idempotent.
            tmp = path.with_suffix('.jsonl.tmp')
            tmp.write_text(''.join(json.dumps(r, ensure_ascii=False)+'\n' for r in rows.values()), encoding='utf-8')
            tmp.replace(path)
            if not data['reviews']:
                state['exhausted'] = True
            elif not next_cursor or next_cursor == cursor or next_cursor in previous_cursors or (accepted and len(rows) == before):
                state['last_error'] = 'Cursor stalled or page contained no new review IDs'
            else:
                previous_cursors.add(cursor)
                state['cursor'] = next_cursor
            write_json(manifest_path, manifest)
            if len(rows) >= args.per_game or state.get('exhausted') or state.get('last_error'):
                print(f'[{index}/{len(games)}] {appid} | {len(rows)}/{args.per_game} | pages={state["pages"]}', flush=True)
            if state.get('exhausted') or state.get('last_error'):
                break
        state['complete'] = len(rows) >= args.per_game
        write_json(manifest_path, manifest)
        if halted:
            break
    manifest['finished_at'] = now()
    manifest['halted'] = halted
    manifest['summary'] = {'selected': len(games),
        'reached_target': sum(manifest['games'].get(str(a),{}).get('count',0)>=args.per_game for a,_ in games),
        'reviews': sum(manifest['games'].get(str(a),{}).get('count',0) for a,_ in games),
        'exhausted': sum(bool(manifest['games'].get(str(a),{}).get('exhausted')) for a,_ in games),
        'failed': sum(bool(manifest['games'].get(str(a),{}).get('last_error')) for a,_ in games)}
    write_json(manifest_path, manifest)
    print(json.dumps(manifest['summary']), flush=True)
    if halted:
        raise SystemExit(2)


if __name__ == '__main__':
    main()
