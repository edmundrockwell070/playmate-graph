#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
app.py —— FastAPI 服务入口

接口设计原则：
  1. 查询使用 GET；按需评论采集使用 POST 创建可复用的后台任务
  2. 返回结构统一 {ok, data, meta}，前端不需要判断多种形态
  3. 每个接口在响应里带上 cost_ms，答辩时可以直接展示性能数字
  4. 挂载静态目录，一个进程同时提供 API 和网页

启动：
    uvicorn app:app --host 0.0.0.0 --port 8000
    # 或
    python app.py
"""
import os
import sys
import time
import traceback
from typing import List, Optional, Literal

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from service import get_service
from steam_library import SteamLibraryError, read_library
from review_analysis import router as review_analysis_router
from routers.auth import router as auth_router
from routers.assistant import router as assistant_router
from routers.rooms import router as rooms_router
from routers.community import router as community_router
from routers.social import admin_router as social_admin_router
from routers.social import router as social_router
from routers.app_release import admin_router as app_release_admin_router
from routers.app_release import router as app_release_router
from routers.notifications import router as notifications_router
from db import ensure_db_ready
from rate_limit import is_rate_limit_enabled
from reviews import ReviewUnavailable, get_reviews
from spark_trending import DATA_KIND, ENGINE, SparkTrendUnavailable, read_spark_trending

HERE = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.normpath(os.path.join(HERE, "..", "frontend"))

app = FastAPI(
    title="玩伴图谱 PlayMate Graph API",
    description="基于知识图谱的 Steam 游戏推荐与玩家组队系统",
    version="1.0.0",
)

app.include_router(review_analysis_router)
app.include_router(auth_router)
app.include_router(assistant_router)
app.include_router(rooms_router)
app.include_router(community_router)
app.include_router(social_router)
app.include_router(social_admin_router)
app.include_router(app_release_router)
app.include_router(app_release_admin_router)
app.include_router(notifications_router)

MAX_REQUEST_BODY_BYTES = 1_048_576  # 1 MiB safety limit for JSON/form requests


class SecurityAndPayloadMiddleware:
    """Pure ASGI middleware adding defensive response headers and capping oversized payloads without buffering SSE."""

    def __init__(self, asgi_app, max_body_bytes: int = MAX_REQUEST_BODY_BYTES):
        self.app = asgi_app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        for key, val in scope.get("headers", []):
            if key.lower() == b"content-length":
                try:
                    if int(val) > self.max_body_bytes:
                        resp = JSONResponse(
                            status_code=413,
                            content={"ok": False, "detail": "请求体过大，请控制在 1MB 以内"},
                        )
                        await resp(scope, receive, send)
                        return
                except ValueError:
                    pass

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {k.lower() for k, _ in headers}
                for hdr_key, hdr_val in (
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"SAMEORIGIN"),
                    (b"referrer-policy", b"strict-origin-when-cross-origin"),
                    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
                ):
                    if hdr_key not in existing:
                        headers.append((hdr_key, hdr_val))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def _cors_settings() -> dict:
    raw = os.environ.get("PLAYMATE_CORS_ORIGINS", "").strip()
    if raw == "*":
        return {"allow_origins": ["*"]}
    if raw:
        origins = [o.strip() for o in raw.split(",") if o.strip()]
        return {"allow_origins": origins}
    return {"allow_origins": [], "allow_origin_regex": r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$"}


app.add_middleware(
    CORSMiddleware,
    **_cors_settings(),
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)
app.add_middleware(SecurityAndPayloadMiddleware)


@app.exception_handler(Exception)
async def _unhandled_exception_handler(_request, exc: Exception):
    print(f"[api:error] Unhandled exception: {exc!r}", file=sys.stderr)
    traceback.print_exc(file=sys.stderr)
    return JSONResponse(status_code=500, content={"ok": False, "detail": "服务器内部处理异常，请稍后重试"})


def ok(data, t0, **meta):
    return {
        "ok": True,
        "data": data,
        "meta": {"cost_ms": round((time.perf_counter() - t0) * 1000, 2), **meta},
    }


@app.on_event("startup")
def _warmup():
    """预热：把数据加载和索引构建放在启动时，避免首个请求超时"""
    t0 = time.perf_counter()
    ensure_db_ready()
    svc = get_service()
    print(f"[api] 数据加载完成 {time.perf_counter() - t0:.2f}s | "
          f"{len(svc.games):,} 游戏 / {len(svc.tag_df):,} 标签")


# ---------------------------------------------------------------------------
# 基础
# ---------------------------------------------------------------------------
@app.get("/api/health")
def health():
    t0 = time.perf_counter()
    svc = get_service()
    return ok({"status": "up", "service": "playmate-graph",
               "games": len(svc.games)}, t0,
              data_mode=svc.src.mode,
              requested_mode=os.environ.get("DATA_MODE", "local"),
              rate_limit_enabled=is_rate_limit_enabled())


@app.get("/api/overview")
def overview():
    t0 = time.perf_counter()
    svc = get_service()
    return ok(svc.overview(), t0)


@app.get("/api/trending")
@app.get("/api/trending/spark")
def spark_trending(limit: int = Query(20, ge=1, le=50)):
    t0 = time.perf_counter()
    try:
        data = read_spark_trending(limit)
    except SparkTrendUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc),
                            headers={"Cache-Control": "no-store"}) from exc
    return JSONResponse(ok(data, t0, data_kind=DATA_KIND, engine=ENGINE),
                        headers={"Cache-Control": "no-store"})


@app.get("/api/tags")
def tags(limit: int = Query(40, ge=1, le=500)):
    t0 = time.perf_counter()
    svc = get_service()
    return ok(svc.src.top_tags(limit), t0)


@app.get("/api/search")
def search(q: str = Query("", description="游戏名关键词"),
           limit: int = Query(20, ge=1, le=100)):
    t0 = time.perf_counter()
    svc = get_service()
    return ok(svc.search(q, limit), t0, query=q)


@app.get("/api/game/{appid}")
def game_detail(appid: str):
    t0 = time.perf_counter()
    svc = get_service()
    g = svc.games.get(str(appid))
    if not g:
        raise HTTPException(404, f"游戏 {appid} 不存在")
    payload = {k: v for k, v in g.items() if not k.endswith("_list")}
    payload["tags_list"] = g["tags_list"]
    payload["genres_list"] = g["genres_list"]
    return ok(payload, t0)


@app.get("/api/game/{appid}/reviews")
def game_reviews(appid: str,
                 language: Literal["schinese", "english", "all"] = "schinese",
                 sort: Literal["helpful", "recent"] = "helpful",
                 limit: int = Query(6, ge=1, le=10)):
    t0 = time.perf_counter()
    if appid not in get_service().games:
        raise HTTPException(404, f"游戏 {appid} 不存在")
    try:
        result = get_reviews(appid, language, sort, limit)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ReviewUnavailable as exc:
        raise HTTPException(502, str(exc)) from exc
    return ok(result, t0)


@app.get("/api/catalog/facets")
def catalog_facets():
    t0 = time.perf_counter()
    return ok(get_service().catalog.facets(), t0)


@app.get("/api/catalog/search")
def catalog_search(
    q: str = Query('', max_length=200), genre: str = Query('', max_length=100),
    min_price: Optional[float] = Query(None, ge=0, allow_inf_nan=False),
    max_price: Optional[float] = Query(None, ge=0, allow_inf_nan=False),
    price_mode: Literal['all', 'free', 'paid', 'unknown'] = 'all',
    only_coop: bool = False,
    sort: Literal['popular', 'price_asc', 'price_desc', 'rating'] = 'popular',
    page: int = Query(1, ge=1), page_size: int = Query(12, ge=1, le=50),
):
    t0 = time.perf_counter()
    try:
        result = get_service().catalog.search(q, genre, min_price, max_price,
                                            price_mode, only_coop, sort, page, page_size)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return ok(result, t0)


# ---------------------------------------------------------------------------
# 推荐
# ---------------------------------------------------------------------------
@app.get("/api/recommend/game/{appid}")
def recommend_by_game(appid: str, topk: int = Query(10, ge=1, le=50)):
    """以一款游戏为种子推荐（内容 + 图谱 + 质量 三路融合）"""
    t0 = time.perf_counter()
    svc = get_service()
    res = svc.recommend_by_game(appid, topk)
    if not res:
        raise HTTPException(404, f"游戏 {appid} 不存在")
    return ok(res, t0, topk=topk)


@app.get("/api/recommend/tags")
def recommend_by_tags(
    tags: str = Query(..., description="逗号分隔的标签，如 Action,Roguelike"),
    topk: int = Query(10, ge=1, le=50),
    only_coop: bool = Query(False, description="只推荐可联机游戏"),
):
    """冷启动：按偏好标签推荐，不依赖任何交互历史"""
    t0 = time.perf_counter()
    svc = get_service()
    tag_list = [t.strip() for t in tags.replace("，", ",").split(",") if t.strip()]
    res = svc.recommend_by_tags(tag_list, topk, only_coop)
    return ok(res, t0, topk=topk, only_coop=only_coop)


@app.get("/api/recommend/steam")
def recommend_steam(account: str = Query(..., min_length=1, max_length=256),
                    topk: int = Query(10, ge=1, le=50)):
    t0 = time.perf_counter()
    try:
        steam_id, library = read_library(account)
        result = get_service().recommend_for_steam(steam_id, library, topk)
    except SteamLibraryError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JSONResponse(ok(result, t0), headers={"Cache-Control": "no-store"})


@app.get("/api/recommend/user/{user_id}")
def recommend_for_user(user_id: str, topk: int = Query(10, ge=1, le=50)):
    """Spark ALS 候选 + 内容偏好 + 图谱邻居 + PageRank 融合推荐。"""
    t0 = time.perf_counter()
    try:
        result = get_service().recommend_for_user(user_id, topk)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    if result is None:
        raise HTTPException(404, f"用户 {user_id} 没有游戏交互记录")
    return ok(result, t0, topk=topk)


# ---------------------------------------------------------------------------
# 组队
# ---------------------------------------------------------------------------
@app.get("/api/team/players")
def team_players():
    t0 = time.perf_counter()
    return ok(get_service().team_players(), t0)


@app.get("/api/recommend/team")
def recommend_team(
    user_ids: str = Query(..., min_length=1, max_length=512,
                          description="2–4 个虚拟玩家 ID，以逗号分隔"),
    strategy: Literal["average", "least_misery"] = "average",
    topk: int = Query(10, ge=1, le=50),
    ownership: Literal["any", "partial", "all_owned", "none"] = "any",
):
    t0 = time.perf_counter()
    ids = [uid.strip() for uid in user_ids.split(",")]
    try:
        result = get_service().recommend_for_team(ids, strategy, topk, ownership=ownership)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return ok(result, t0)


@app.get("/api/users")
def users(limit: int = Query(50, ge=1, le=500)):
    t0 = time.perf_counter()
    svc = get_service()
    us = svc.src.users() if callable(getattr(svc.src, "users", None)) else []
    return ok(us[:limit], t0, total=len(us))


@app.get("/api/match/{user_id}")
def match(user_id: str, topk: int = Query(8, ge=1, le=50)):
    """给指定用户找组队搭子（共同可联机游戏是硬约束）"""
    t0 = time.perf_counter()
    svc = get_service()
    res = svc.match_playmates(user_id, topk)
    if "error" in res:
        raise HTTPException(404, res["error"])
    return ok(res, t0, topk=topk)


# ---------------------------------------------------------------------------
# 图谱
# ---------------------------------------------------------------------------
@app.get("/api/graph/communities")
def graph_communities(limit: int = Query(30, ge=1, le=500),
                      min_size: int = Query(2, ge=1, le=1000)):
    """GraphFrames 标签传播社区与连通分量概览。"""
    t0 = time.perf_counter()
    try:
        data = get_service().communities.overview(limit, min_size)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    return ok(data, t0)


@app.get("/api/graph/community/{label}")
def graph_community(label: str, graph_limit: int = Query(32, ge=5, le=60)):
    """一个社区的核心游戏和可浏览的关系图样本。"""
    t0 = time.perf_counter()
    data = get_service().communities.detail(label, graph_limit)
    if data is None:
        raise HTTPException(404, f"社区 {label} 不存在")
    return ok(data, t0)


@app.get("/api/graph/{appid}")
def graph(appid: str, depth: int = Query(2, ge=1, le=3),
          limit: int = Query(40, ge=5, le=200)):
    t0 = time.perf_counter()
    svc = get_service()
    res = svc.subgraph(appid, depth, limit)
    if not res:
        raise HTTPException(404, f"游戏 {appid} 不存在")
    return ok(res, t0, depth=depth, nodes=len(res["nodes"]), edges=len(res["edges"]))


# ---------------------------------------------------------------------------
# 静态资源：前端
# ---------------------------------------------------------------------------
if os.path.isdir(FRONTEND_DIR):
    app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")

    @app.get("/sw.js")
    def service_worker():
        sw_js = os.path.join(FRONTEND_DIR, "sw.js")
        if os.path.exists(sw_js):
            return FileResponse(
                sw_js,
                media_type="application/javascript; charset=utf-8",
                headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
            )
        return JSONResponse({"ok": False, "error": "frontend/sw.js 不存在"}, status_code=404)

    @app.get("/admin")
    def community_admin_page():
        admin_html = os.path.join(FRONTEND_DIR, "admin.html")
        if os.path.exists(admin_html):
            return FileResponse(admin_html, media_type="text/html; charset=utf-8")
        return JSONResponse({"ok": False, "error": "frontend/admin.html 不存在"}, status_code=404)

    @app.get("/")
    def index():
        idx = os.path.join(FRONTEND_DIR, "index.html")
        if os.path.exists(idx):
            return FileResponse(idx, media_type="text/html; charset=utf-8")
        return JSONResponse({"ok": False, "error": "frontend/index.html 不存在"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
