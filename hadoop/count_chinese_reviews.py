"""Query only review counts for games with >50,000 reviews in the MR1 snapshot.
Chinese = schinese + tchinese. No review text or author IDs are saved.
One reusable HTTP session, starts at least 1 second apart; stops on HTTP 429/403.
Same-day successful queries are resumable; transient errors get one retry.
"""
import csv
import hashlib
import json
from pathlib import Path
import threading
import time
import sys
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
import urllib.error
import urllib.parse
import urllib.request
import requests

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'data/out/mr1_clean.tsv'
TZ = timezone(timedelta(hours=8))
DAY = datetime.now(TZ).strftime('%Y-%m-%d')
OUT = ROOT / 'docs/review-counts' / DAY
OUT.mkdir(parents=True, exist_ok=True)
FILE = OUT / 'counts.json'
stop = threading.Event()
gate = threading.Lock()
next_start = 0.0
session = requests.Session()
session.trust_env = False
session.proxies = {'http': 'http://127.0.0.1:7890', 'https': 'http://127.0.0.1:7890'}
session.headers.update({'User-Agent': 'PlayMate-Graph-Research-Probe/1.0', 'Accept': 'application/json'})
REQUEST_PARAMS = {'filter': 1, 'languages': ['schinese', 'tchinese'], 'purchase_type': 1,
                  'review_type': 0, 'num_per_page': 1, 'cursor': '*', 'filter_offtopic_activity': True}


def fetch(game):
    global next_start
    result = dict(game)
    for attempt in range(2):
        if stop.is_set():
            return None
        with gate:
            delay = max(0, next_start-time.monotonic())
            if stop.wait(delay):
                return None
            next_start = time.monotonic()+1.0
        params = dict(REQUEST_PARAMS, appid=game['appid'])
        url = 'https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/?' + urllib.parse.urlencode({'input_json': json.dumps(params)})
        result['attempts'] = attempt+1
        result['queried_at'] = datetime.now(TZ).isoformat(timespec='seconds')
        try:
            with session.get(url, timeout=(5, 10)) as response:
                response.raise_for_status()
                raw = response.json()
                d = raw.get('response', raw)
            total = d.get('total_matching')
            summary = d.get('query_summary', {})
            if not isinstance(total, int) or total < 0:
                raise ValueError('Missing or invalid total_matching; not counted as zero')
            samples = d.get('reviews', [])
            if any(r.get('language') not in REQUEST_PARAMS['languages'] for r in samples):
                raise ValueError('Unexpected sample language')
            result.update(ok=True, chinese_reviews=total,
                          total_positive=summary.get('total_positive'),
                          total_negative=summary.get('total_negative'),
                          summary_total=summary.get('total_reviews'),
                          sample_languages=[r.get('language') for r in samples])
            result.pop('error', None)
            return result
        except requests.HTTPError as exc:
            status = exc.response.status_code
            result.update(ok=False, error=f'HTTP {status}')
            if status in (401, 403, 429):
                result['retry_after'] = exc.response.headers.get('Retry-After')
                stop.set()
                return result
            if status < 500:
                return result
        except Exception as exc:
            result.update(ok=False, error=type(exc).__name__+': '+str(exc))
        if attempt == 0:
            stop.wait(3)
    return result


def main():
    source_hash = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    with SOURCE.open(encoding='utf-8') as f:
        games = [{'appid': int(r[0]), 'name': r[1], 'snapshot_all_language_reviews': int(float(r[15] or 0))}
                 for r in csv.reader(f, delimiter='\t') if int(float(r[15] or 0)) > 50000]
    assert len({g['appid'] for g in games}) == len(games)
    report = {'source': SOURCE.name, 'source_sha256': source_hash, 'threshold': '>50000',
              'parameters': REQUEST_PARAMS, 'started_at': datetime.now(TZ).isoformat(timespec='seconds'),
              'expected_games': len(games), 'results': []}
    if FILE.exists():
        previous = json.loads(FILE.read_text(encoding='utf-8'))
        if previous.get('source_sha256') == source_hash and previous.get('parameters') == REQUEST_PARAMS:
            report['results'] = [r for r in previous['results'] if r.get('ok') or '--pending-only' in sys.argv]
    done = {r['appid'] for r in report['results']}

    def save():
        valid = [r for r in report['results'] if r.get('ok')]
        report['summary'] = {'succeeded': len(valid), 'failed': len(report['results'])-len(valid),
                             'pending': len(games)-len(report['results']),
                             'chinese_reviews_sum': sum(r['chinese_reviews'] for r in valid),
                             'zero_review_games': sum(r['chinese_reviews']==0 for r in valid)}
        report['updated_at'] = datetime.now(TZ).isoformat(timespec='seconds')
        FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        return report['summary']

    print(f'Querying {len(games)} games; cached {len(done)}; Chinese includes simplified and traditional.', flush=True)
    save()
    consecutive_failures = 0
    with ThreadPoolExecutor(max_workers=1) as pool:
        futures = [pool.submit(fetch, g) for g in games if g['appid'] not in done]
        for future in as_completed(futures):
            result = future.result()
            if result is None:
                continue
            report['results'].append(result)
            consecutive_failures = 0 if result.get('ok') else consecutive_failures + 1
            if consecutive_failures >= 5:
                report['stop_reason'] = 'Five consecutive failures; stopped to avoid repeated failing requests.'
                stop.set()
            s = save()
            if len(report['results']) % 20 == 0 or not result.get('ok'):
                print(json.dumps(s), flush=True)
    report['stopped_early'] = stop.is_set()
    s = save()
    print('FINAL '+json.dumps(s), flush=True)
    print('Output: '+str(FILE), flush=True)


if __name__ == '__main__':
    main()
