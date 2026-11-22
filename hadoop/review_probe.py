"""Small public-review feasibility probe: at most 5 games x 2 pages.
No API key, login cookies, or reviewer identity are collected.
"""
import json
import statistics
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'docs' / 'review-probe'
OUT.mkdir(parents=True, exist_ok=True)
STAMP = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')
GAMES = [(252490, 'Rust'), (413150, 'Stardew Valley'), (730, 'Counter-Strike 2'),
         (1091500, 'Cyberpunk 2077'), (570, 'Dota 2')]
report = {'tested_at': STAMP, 'probes': [], 'games': []}


def save():
    (OUT / 'results.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')


def request(kind, appid, route, cursor='*', language='schinese'):
    if kind == 'new':
        params = {'appid': appid, 'filter': 1, 'languages': [language],
                  'purchase_type': 1, 'review_type': 0, 'num_per_page': 100, 'cursor': cursor}
        url = 'https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/?' + urllib.parse.urlencode({'input_json': json.dumps(params)})
    elif kind == 'old':
        params = dict(json=1, filter='recent', language=language, purchase_type='all',
                      review_type='all', num_per_page=100, cursor=cursor)
        url = f'https://store.steampowered.com/appreviews/{appid}?' + urllib.parse.urlencode(params)
    else:
        url = f'https://steamcommunity.com/app/{appid}/reviews/?browsefilter=mostrecent&l=schinese'
    proxies = {} if route == 'direct' else {'http': 'http://127.0.0.1:7890', 'https': 'http://127.0.0.1:7890'}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies))
    req = urllib.request.Request(url, headers={'User-Agent': 'PlayMate-Graph-Research-Probe/1.0', 'Accept': 'application/json' if kind != 'html' else 'text/html'})
    result = {'endpoint': kind, 'route': route, 'appid': appid, 'language': language}
    start = time.monotonic()
    data = None
    try:
        with opener.open(req, timeout=15) as response:
            body = response.read(4_000_000)
            result.update(status=response.status, content_type=response.headers.get('Content-Type'),
                          final_path=urllib.parse.urlsplit(response.url).path, bytes=len(body))
            if kind == 'html':
                text = body.decode('utf-8', 'replace')
                result['review_cards'] = text.count('apphub_CardTextContent')
            else:
                try:
                    raw = json.loads(body)
                    data = raw.get('response', raw)
                    if not isinstance(data, dict) or not isinstance(data.get('reviews'), list):
                        result['error'] = 'JSON response has no reviews list'
                        data = None
                    else:
                        result.update(returned=len(data['reviews']), cursor_present=bool(data.get('cursor')),
                                      total_matching=data.get('total_matching'), query_summary=data.get('query_summary'))
                except (ValueError, AttributeError):
                    result['error'] = 'Response was not a review JSON object'
    except urllib.error.HTTPError as exc:
        result.update(status=exc.code, error=f'HTTP {exc.code}', retry_after=exc.headers.get('Retry-After'))
    except Exception as exc:
        result['error'] = type(exc).__name__ + ': ' + str(exc)
    result['seconds'] = round(time.monotonic()-start, 2)
    report['probes'].append(result)
    save()
    print(json.dumps(result, ensure_ascii=True), flush=True)
    return data, result


def main():
    chosen = None
    # Test supported endpoints over normal direct and the project's existing local proxy.
    # Stop probing an endpoint on explicit denial/rate limiting; do not route around it.
    for kind in ('new', 'old'):
        for route in ('proxy', 'direct'):
            data, result = request(kind, GAMES[0][0], route)
            if result.get('status') in (401, 403, 429):
                break
            if data and data['reviews']:
                chosen = kind, route, data
                break
            time.sleep(1)
        if chosen:
            break
    if not chosen:
        request('html', GAMES[0][0], 'proxy')
        report['conclusion'] = 'No working paginated review JSON endpoint found in this run.'
    else:
        kind, route, first = chosen
        report['selected_endpoint'] = kind
        report['selected_route'] = route
        for index, (appid, name) in enumerate(GAMES):
            if index:
                time.sleep(1)
                first, result = request(kind, appid, route)
                if result.get('status') in (401, 403, 429):
                    report['stopped_on_http'] = result['status']
                    break
            if not first:
                report['games'].append({'appid': appid, 'name': name, 'error': 'first page failed'})
                continue
            rows1 = first['reviews']
            cursor = first.get('cursor')
            second = None
            if rows1 and cursor and cursor != '*':
                time.sleep(1)
                second, result = request(kind, appid, route, cursor)
            rows2 = second['reviews'] if second else []
            ids1 = {str(r.get('recommendationid')) for r in rows1}
            ids2 = {str(r.get('recommendationid')) for r in rows2}
            unique = {str(r.get('recommendationid')): r for r in rows1 + rows2}
            rows = list(unique.values())
            lengths = [len(r.get('review', '').strip()) for r in rows]
            checks = {
                'review_id': sum(bool(r.get('recommendationid')) for r in rows),
                'text': sum(bool(r.get('review', '').strip()) for r in rows),
                'recommendation_label': sum(isinstance(r.get('voted_up'), bool) for r in rows),
                'created_time': sum(bool(r.get('timestamp_created')) for r in rows),
                'playtime_at_review': sum('playtime_at_review' in r.get('author', {}) for r in rows),
            }
            summary = {'appid': appid, 'name': name, 'page1': len(rows1), 'page2': len(rows2),
                       'unique': len(rows), 'duplicate_between_pages': len(ids1 & ids2),
                       'cursor_advanced': bool(second and second.get('cursor') != cursor),
                       'chinese': sum(r.get('language') == 'schinese' for r in rows),
                       'positive': sum(r.get('voted_up') is True for r in rows),
                       'negative': sum(r.get('voted_up') is False for r in rows),
                       'short_under_10': sum(n < 10 for n in lengths),
                       'median_chars': statistics.median(lengths) if lengths else 0,
                       'field_coverage': checks}
            report['games'].append(summary)
            # Save only fields needed for analysis; omit author SteamID and profile.
            with (OUT / f'{appid}_sample.jsonl').open('w', encoding='utf-8') as f:
                for r in rows:
                    kept = {k: r.get(k) for k in ('recommendationid','language','review','voted_up',
                            'timestamp_created','timestamp_updated','votes_up','votes_funny',
                            'steam_purchase','received_for_free','written_during_early_access')}
                    kept.update(appid=appid, playtime_at_review=r.get('author', {}).get('playtime_at_review'))
                    f.write(json.dumps(kept, ensure_ascii=False)+'\n')
            save()
            print('GAME ' + json.dumps(summary, ensure_ascii=True), flush=True)
            if second is None and rows1 and result.get('status') in (401, 403, 429):
                report['stopped_on_http'] = result['status']
                break
        report['conclusion'] = 'Small-sample results only; not proof of large-scale availability or representative sentiment.'
    save()
    print('Saved results to ' + str(OUT), flush=True)


if __name__ == '__main__':
    main()
