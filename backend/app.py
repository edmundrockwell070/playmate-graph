#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
app.py —— FastAPI 服务入口

接口设计原则：
  1. 所有接口都是幂等 GET（除健康检查），方便缓存和前端直连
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

HERE = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.normpath(os.path.join(HERE, "..", "frontend"))

app = FastAPI(
    title="玩伴图谱 PlayMate Graph API",
    description="基于知识图谱的 Steam 游戏推荐与玩家组队系统",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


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
    return ok({"status": "up", "games": len(svc.games)}, t0,
              data_mode=os.environ.get("DATA_MODE", "local"))


@app.get("/api/overview")
def overview():
    t0 = time.perf_counter()
    svc = get_service()
    return ok(svc.overview(), t0)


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
):
    t0 = time.perf_counter()
    ids = [uid.strip() for uid in user_ids.split(",")]
    try:
        result = get_service().recommend_for_team(ids, strategy, topk)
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

    @app.get("/")
    def index():
        idx = os.path.join(FRONTEND_DIR, "index.html")
        if os.path.exists(idx):
            return FileResponse(idx, media_type="text/html; charset=utf-8")
        return JSONResponse({"ok": False, "error": "frontend/index.html 不存在"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
