"""Read offline, aggregated review analysis without exposing author identities."""
import json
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
