"""Read offline, aggregated review analysis without exposing author identities."""
import json
from functools import lru_cache
from pathlib import Path
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from urllib.parse import urlsplit
from review_on_demand import Unavailable, get_jobs

router = APIRouter()
SNAPSHOT = Path(__file__).resolve().parents[1] / 'data/out/review_analysis/summary.json'


@router.get('/api/review-analysis')
def review_analysis():
    try:
        data = json.loads(SNAPSHOT.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise HTTPException(503, '评论分析结果尚未生成，请先运行离线分析任务') from None
    from service import get_service
    catalog = get_service().games
    for game in data['games']:
        game['name'] = catalog.get(game['appid'], {}).get('name', game['appid'])
    return {'ok': True, 'data': data, 'meta': {'data_kind': 'observed_sample'}}


class CollectRequest(BaseModel):
    appid: str = Field(min_length=1, max_length=10, pattern=r'^[0-9]+$')


@router.get('/api/review-analysis/batch/{appid}')
def batch_review_analysis(appid: str):
    if not appid.isascii() or not appid.isdigit() or len(appid) > 10:
        raise HTTPException(400, '无效的游戏编号')
    path = SNAPSHOT.parent.parent / 'review_spark' / 'summary.json'
    try:
        snapshot = json.loads(path.read_text(encoding='utf-8'))
        if snapshot['schema_version'] != 1:
            raise ValueError('Unsupported batch snapshot')
        game = snapshot['games'].get(appid)
        data = {field: snapshot[field] for field in ('run', 'generated_at', 'totals', 'aspects')}
    except FileNotFoundError:
        raise HTTPException(404, 'Spark 批量分析结果尚未生成') from None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(503, 'Spark 批量分析结果暂不可用') from None
    if game is None:
        raise HTTPException(404, '该游戏未纳入此批样本')
    return {'ok': True, 'data': dict(data, game=game)}


@lru_cache(maxsize=1)
def _read_published_topics(path, _revision):
    snapshot = json.loads(path.read_text(encoding='utf-8'))
    run = snapshot['run']
    check = snapshot['comparison']['published_snapshot']
    games = len(snapshot['games'])
    if (snapshot['schema_version'] != 1 or run['execution'] != 'spark_workers'
            or not games or run['games'] != games
            or check['matched_games'] != games or check['total_games'] != games
            or check['matched_groups'] != 2 * games or check['total_groups'] != 2 * games
            or check['mismatched_groups'] or check['mismatched_review_counts']):
        raise ValueError('Unverified Spark topic snapshot')
    return snapshot


def _spark_topics(appid, analyzed_reviews):
    path = SNAPSHOT.parent.parent / 'review_spark' / 'topics.json'
    try:
        stat = path.stat()
        snapshot = _read_published_topics(path, (stat.st_mtime_ns, stat.st_size))
        game = snapshot['games'].get(appid)
        if game is not None and game['analyzed_reviews'] == analyzed_reviews:
            return game['topics'], {
                'engine': 'spark',
                'games': snapshot['run']['games'],
                'generated_at': snapshot['generated_at'],
            }
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return None


@router.get('/api/review-analysis/nlp/{appid}')
def advanced_review_analysis(appid: str):
    if not appid.isascii() or not appid.isdigit() or len(appid)>10:
        raise HTTPException(400, '无效的游戏编号')
    path=SNAPSHOT.parent.parent/'review_nlp'/(appid+'.json')
    try:
        data=json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise HTTPException(404, '该游戏暂未运行 ABSA 和主题建模，基础分析仍可使用') from None
    except (OSError,ValueError):
        raise HTTPException(503, '增强分析结果暂时不可用') from None
    topics = _spark_topics(appid, data.get('audit', {}).get('analyzed_reviews'))
    if topics is not None:
        data['topics'], data['topics_source'] = topics
    return {'ok':True,'data':data}


@router.get('/api/review-analysis/search')
def search_reviews(q: str = Query(min_length=1, max_length=100), online: bool = False):
    if not q.strip():
        raise HTTPException(400, '请输入游戏名或 Steam AppID')
    from service import get_service
    svc = get_service()
    hits = svc.search(q.strip(), 15)
    if q.strip() in svc.games:
        hits.insert(0, svc.games[q.strip()])
    return {'ok': True, 'data': get_jobs().search(q, hits, online)}


@router.post('/api/review-analysis/jobs')
def collect_reviews(body: CollectRequest, request: Request):
    origin = request.headers.get('origin')
    if origin and urlsplit(origin).netloc != request.headers.get('host'):
        raise HTTPException(403, '请从本站页面发起采集')
    from service import get_service
    try:
        result = get_jobs().submit(body.appid, get_service().games)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Unavailable as exc:
        raise HTTPException(429, str(exc), headers={'Retry-After': '60'}) from exc
    return {'ok': True, 'data': result}


@router.get('/api/review-analysis/jobs/{appid}')
def collection_status(appid: str):
    try:
        status = get_jobs().status(appid)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if status is None:
        raise HTTPException(404, '未找到此采集任务')
    return {'ok': True, 'data': status}


@router.get('/api/review-analysis/result/{appid}')
def collection_result(appid: str):
    try:
        data = get_jobs().result(appid)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if data is None:
        raise HTTPException(404, '该游戏的分析尚未生成')
    from service import get_service
    catalog = get_service().games
    for game in data['games']:
        game['appid'] = str(game['appid'])
        game['name'] = game.get('name') or catalog.get(game['appid'], {}).get('name', game['appid'])
    return {'ok': True, 'data': data, 'meta': {'data_kind': 'observed_sample'}}
