"""Bounded, persistent, single-worker review jobs for the interactive website."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import copy
import json
import os
from pathlib import Path
import sys
import subprocess
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, ProxyHandler, build_opener
from search_terms import chinese_name, match_rank, normalize_text, search_keys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'hadoop'))
from analyze_reviews import analyze
from review_protocol import review_page

ACTIVE = {'queued', 'resolving', 'collecting', 'analyzing'}
TARGET = 300


def stamp():
    return datetime.now(timezone.utc).isoformat()


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)


def read(path, default=None):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return default


def app_id(value):
    value = str(value)
    if not value.isascii() or not value.isdigit() or not 0 < int(value) <= 4294967295:
        raise ValueError('请输入有效的 Steam AppID')
    return str(int(value))


class Unavailable(Exception):
    def __init__(self, message, retry_at=0):
        super().__init__(message)
        self.retry_at = retry_at


class SteamClient:
    """One request at a time, with a persisted cooldown shared by search and jobs."""
    def __init__(self, state_path):
        self.state_path = state_path
        self.lock = threading.Lock()
        self.last_request = 0
        proxy = os.environ.get('PLAYMATE_REVIEW_PROXY', '').strip()
        self.proxy = proxy
        self.windows_python = os.environ.get('PLAYMATE_REVIEW_WINDOWS_PYTHON', '').strip()
        self.opener = build_opener(ProxyHandler({'http': proxy, 'https': proxy} if proxy else {}))

    def fetch(self, url, params):
        with self.lock:
            deadline = read(self.state_path, {}).get('retry_at', 0)
            if deadline > time.time():
                raise Unavailable('Steam 连接正在冷却，请到提示时间后重试。', deadline)
            time.sleep(max(0, 5 - (time.monotonic() - self.last_request)))
            try:
                if self.windows_python:
                    source = Path(__file__).with_name('review_http_bridge.py').read_text(encoding='utf-8')
                    process = subprocess.run([self.windows_python, '-X', 'utf8', '-B', '-c', source],
                        input=json.dumps({'url':url, 'params':params, 'proxy':self.proxy}),
                        capture_output=True, encoding='utf-8', timeout=25, check=True)
                    data = json.loads(process.stdout)
                    if data['status'] != 200:
                        raise HTTPError(url, data['status'], 'Steam request failed', data['headers'], None)
                    return data['body'], data['headers']
                request = Request(url + '?' + urlencode(params), headers={'User-Agent': 'PlayMate-Graph-Research-Pilot/1.0'})
                with self.opener.open(request, timeout=20) as response:
                    payload = response.read(2_000_001)
                    headers = dict(response.headers)
                    result = response.headers.get('X-eresult')
                    if result is not None:
                        headers['X-eresult'] = result
                if len(payload) > 2_000_000:
                    raise ValueError('Response too large')
                return json.loads(payload), headers
            except HTTPError as exc:
                delay = 3600 if exc.code == 429 else 300
                if exc.code == 429 and exc.headers.get('Retry-After'):
                    value = exc.headers['Retry-After']
                    try:
                        delay = max(60, int(value))
                    except ValueError:
                        try:
                            delay = max(60, parsedate_to_datetime(value).timestamp() - time.time())
                        except (ValueError, TypeError, OverflowError):
                            pass
                deadline = time.time() + delay
                atomic(self.state_path, {'retry_at': deadline, 'status': exc.code})
                exc.close()
                raise Unavailable('Steam 暂时拒绝请求，已保留进度；请稍后重试。', deadline) from exc
            except (URLError, TimeoutError, OSError, ValueError, subprocess.SubprocessError) as exc:
                deadline = time.time() + 60
                atomic(self.state_path, {'retry_at': deadline})
                raise Unavailable('暂时无法连接 Steam，已保留进度，请稍后重试。', deadline) from exc
            finally:
                self.last_request = time.monotonic()


class ReviewJobs:
    def __init__(self, root=ROOT, client=None, executor=None):
        self.root = Path(root)
        self.folder = self.root / 'data/reviews/on-demand'
        self.outputs = self.root / 'data/out/review_analysis/on-demand'
        self.jobs = {}
        self.lock = threading.RLock()
        self.client = client or SteamClient(self.folder / 'network.json')
        self.executor = executor or ThreadPoolExecutor(max_workers=1, thread_name_prefix='review-collection')
        self.search_cache = {}
        self.discovered = read(self.folder / 'games.json', {})
        for path in self.folder.glob('*/job.json'):
            job = read(path)
            if job['state'] in ACTIVE:
                job.update(state='interrupted', message='服务曾重启，点击继续可从已保存进度恢复。', updated_at=stamp())
                atomic(path, job)
            self.jobs[job['appid']] = job

    def _save(self, job, **fields):
        with self.lock:
            job.update(fields, updated_at=stamp())
            atomic(self.folder / job['appid'] / 'job.json', job)

    def result(self, appid):
        appid = app_id(appid)
        cached = read(self.outputs / (appid + '.json'))
        if cached is not None:
            return cached
        report = read(self.root / 'data/out/review_analysis/summary.json', {})
        if any(str(g['appid']) == appid for g in report.get('games', [])):
            return report
        return None

    def search(self, query, local_hits, online=False):
        query = query.strip()
        words = normalize_text(query).split()
        hits = {str(g['appid']): {'appid': str(g['appid']), 'name': g['name']} for g in local_hits}
        with self.lock:
            for aid, game in self.discovered.items():
                if query == aid or match_rank(words, search_keys(aid, game['name'])) is not None:
                    hits.setdefault(aid, dict(game))
        warning = None
        if online or not hits:
            try:
                if query.isascii() and query.isdigit():
                    aid = app_id(query)
                    body, _ = self.client.fetch('https://store.steampowered.com/api/appdetails', {'appids': aid, 'l': 'schinese'})
                    detail = body.get(aid, {})
                    if detail.get('success') and detail.get('data', {}).get('type') == 'game':
                        hits[aid] = {'appid': aid, 'name': detail['data']['name']}
                else:
                    with self.lock:
                        cached = self.search_cache.get(query)
                    if cached and time.time() - cached[0] < 600:
                        body = cached[1]
                    else:
                        body, _ = self.client.fetch('https://store.steampowered.com/api/storesearch/', {'term': query, 'l': 'schinese', 'cc': 'CN'})
                        if not isinstance(body.get('items'), list):
                            raise ValueError('Invalid search response')
                        with self.lock:
                            if len(self.search_cache) >= 100:
                                self.search_cache.clear()
                            self.search_cache[query] = (time.time(), body)
                    for item in body['items'][:15]:
                        aid = app_id(item['id'])
                        hits.setdefault(aid, {'appid': aid, 'name': str(item['name'])})
            except (Unavailable, ValueError, KeyError, TypeError) as exc:
                warning = str(exc) if isinstance(exc, Unavailable) else 'Steam 搜索暂时不可用，可以尝试输入 AppID。'
        with self.lock:
            # Keep verified search identities server-side, rather than trusting a submitted name.
            for aid, item in hits.items():
                self.discovered[aid] = item
            atomic(self.folder / 'games.json', self.discovered)
        report = read(self.root / 'data/out/review_analysis/summary.json', {})
        ready = {str(g['appid']) for g in report.get('games', [])}
        items = []
        for aid, item in list(hits.items())[:20]:
            items.append({**item, 'name_zh': chinese_name(aid),
                          'has_analysis': aid in ready or (self.outputs / (aid + '.json')).exists()})
        return {'items': items, 'warning': warning}

    def status(self, appid):
        with self.lock:
            job = self.jobs.get(app_id(appid))
            return copy.deepcopy(job) if job else None

    def submit(self, appid, catalog):
        appid = app_id(appid)
        with self.lock:
            result = self.result(appid)
            if result is not None:
                game = next(g for g in result['games'] if str(g['appid']) == appid)
                return dict(appid=appid, name=game.get('name', catalog.get(appid, {}).get('name', appid)),
                            state='complete', count=game['sample_rows'], target=TARGET, cached=True,
                            message='已找到保存的分析结果。', result_url='/api/review-analysis/result/' + appid)
            old = self.jobs.get(appid)
            if old and old['state'] in ACTIVE:
                return copy.deepcopy(old)
            if old and (old.get('retry_at', 0) > time.time() or (old['state'] == 'empty' and time.time() - old.get('finished_epoch', 0) < 86400)):
                return copy.deepcopy(old)
            if sum(job['state'] in ACTIVE for job in self.jobs.values()) >= 10:
                raise Unavailable('采集队列已满，请稍后再试。', time.time() + 60)
            identity = catalog.get(appid) or self.discovered.get(appid)
            if not identity:
                raise ValueError('请先搜索并选择具体游戏，再开始分析。')
            job = old or dict(appid=appid, cursor='*', count=0, pages=0, target=TARGET, created_at=stamp())
            if old and old['state'] == 'empty':
                job.update(cursor='*', count=0, pages=0, exhausted=False)
            self.jobs[appid] = job
            self._save(job, name=identity['name'], state='queued', message='已加入采集队列。', retry_at=0,
                       result_url='/api/review-analysis/result/' + appid)
            self.executor.submit(self._run, appid, appid in catalog)
            return copy.deepcopy(job)

    def _run(self, appid, catalog_game):
        job = self.jobs[appid]
        path = self.folder / appid / 'reviews.jsonl'
        try:
            self._save(job, state='resolving', message='正在确认游戏信息。')
            if not catalog_game:
                body, _ = self.client.fetch('https://store.steampowered.com/api/appdetails', {'appids': appid, 'l': 'schinese'})
                detail = body.get(appid, {})
                if not detail.get('success') or detail.get('data', {}).get('type') != 'game':
                    raise ValueError('此条目不是可分析的游戏，或 Steam 暂时未返回游戏信息。')
                self._save(job, name=detail['data']['name'])
            rows = {str(r['recommendationid']): r for r in
                    (json.loads(line) for line in path.read_text(encoding='utf-8').split('\n') if line.strip())} if path.exists() else {}
            seen_cursors = set()
            for _ in range(40):
                if len(rows) >= TARGET or job.get('exhausted'):
                    break
                self._save(job, state='collecting', count=len(rows), message='正在采集简体和繁体中文评论。')
                cursor = job['cursor']
                params = dict(appid=int(appid), filter=1, languages=['schinese', 'tchinese'], purchase_type=1,
                              review_type=0, num_per_page=min(100, TARGET-len(rows)), cursor=cursor,
                              filter_offtopic_activity=True)
                raw, headers = self.client.fetch('https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/', {'input_json': json.dumps(params)})
                try:
                    data, accepted, excluded = review_page(raw, headers, params['languages'])
                except (ValueError, TypeError, AttributeError) as exc:
                    raise ValueError('Steam 返回的评论格式暂时异常，已保留断点，请稍后重试。') from exc
                before = len(rows)
                for review in accepted:
                    kept = {k: review.get(k) for k in ('recommendationid', 'language', 'review', 'voted_up',
                            'timestamp_created', 'timestamp_updated', 'votes_up', 'votes_funny',
                            'steam_purchase', 'received_for_free', 'written_during_early_access')}
                    kept.update(appid=int(appid), collected_at=stamp(), playtime_at_review=review.get('author', {}).get('playtime_at_review'))
                    rows[str(review['recommendationid'])] = kept
                temp = path.with_suffix('.jsonl.tmp')
                temp.write_text(''.join(json.dumps(r, ensure_ascii=False)+'\n' for r in rows.values()), encoding='utf-8')
                temp.replace(path)
                next_cursor = data.get('cursor')
                exhausted = not data['reviews']
                stalled = not exhausted and (not next_cursor or next_cursor == cursor or next_cursor in seen_cursors or (accepted and len(rows) == before))
                self._save(job, count=len(rows), pages=job['pages']+1, exhausted=exhausted,
                           cursor=next_cursor if next_cursor and not stalled else cursor,
                           excluded_languages=sum(excluded.values())+job.get('excluded_languages', 0))
                if stalled and len(rows) < TARGET:
                    raise ValueError('Steam 分页未继续前进，已保存数据，请稍后重试。')
                seen_cursors.add(cursor)
            if len(rows) < TARGET and not job.get('exhausted'):
                raise ValueError('本轮达到分页上限，已保存数据，可以稍后继续。')
            if not rows:
                self._save(job, state='empty', message='当前筛选条件下没有可用的中文评论，暂不能生成分析。', finished_epoch=time.time())
                return
            self._save(job, state='analyzing', message='评论已保存，正在分析评价原因和时间趋势。')
            report, _ = analyze([path])
            report['games'][0]['name'] = job['name']
            report['sampling'] = '按需采集的最近中文评论，最多300条；属于便利样本，不能代表全量玩家口碑。'
            atomic(self.outputs / (appid + '.json'), report)
            self._save(job, state='complete', finished_epoch=time.time(), message='分析完成。' if not job.get('exhausted') else '可用中文评论已取完，分析完成。')
        except Unavailable as exc:
            self._save(job, state='paused', message=str(exc), retry_at=exc.retry_at or time.time()+60)
        except Exception as exc:
            message = str(exc) if isinstance(exc, ValueError) else '本轮分析未完成，已保留断点，请稍后重试。'
            self._save(job, state='failed', message=message, retry_at=time.time()+60)


_jobs = None
_instance_lock = threading.Lock()


def get_jobs():
    global _jobs
    with _instance_lock:
        if _jobs is None:
            _jobs = ReviewJobs()
        return _jobs
