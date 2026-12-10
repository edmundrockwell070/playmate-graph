"""Deterministic PlayMate Graph tools exposed to LLM function calling and local fallback."""
import json
import os
from typing import Any, Optional

from rag.retriever import RagIndexUnavailable, RagRetriever
from search_terms import chinese_name
from service import get_service

ASPECT_LABELS = {
    "gameplay": "玩法 / 操作",
    "story": "剧情 / 叙事",
    "visual": "画面 / 美术",
    "performance": "优化 / 稳定性",
    "online": "服务器 / 联机",
    "value": "付费 / 性价比",
}

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "search_games",
            "description": "按关键词、语义描述、类型、美元预算或联机需求检索 Steam 游戏目录，返回价格、联机属性与是否有深度评论分析。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "游戏名、玩法描述或关键词，如 '合作生存建造'、'星露谷'"},
                    "genre": {"type": "string", "description": "Steam 类型，如 Action, Indie, RPG, Simulation, Strategy"},
                    "max_price_usd": {"type": "number", "description": "最高美元价格上限，如 15"},
                    "only_coop": {"type": "boolean", "description": "是否仅返回支持合作/多人联机的游戏"},
                    "sort": {
                        "type": "string",
                        "enum": ["popular", "price_asc", "price_desc", "rating"],
                        "description": "排序方式",
                    },
                    "limit": {"type": "integer", "description": "返回条数，1-12，默认 8"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recommend_similar_games",
            "description": "以一款已知游戏为种子，结合 IDF 加权标签相似度与 MapReduce 图谱邻居推荐相似游戏及共同标签理由。",
            "parameters": {
                "type": "object",
                "properties": {
                    "game_query": {"type": "string", "description": "种子游戏名或 Steam AppID，如 'Rust'、'星露谷物语'、'252490'"},
                    "topk": {"type": "integer", "description": "推荐数量，默认 6"},
                    "only_coop": {"type": "boolean", "description": "是否仅保留可联机游戏"},
                    "max_price_usd": {"type": "number", "description": "可选：最高美元预算"},
                },
                "required": ["game_query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_game_review_evidence",
            "description": "查询指定游戏的中文评论深度分析（六方面情感分布、LDA 主题热词）以及与用户关注点匹配的真实玩家评论原文与评论编号。",
            "parameters": {
                "type": "object",
                "properties": {
                    "game_query": {"type": "string", "description": "游戏名或 AppID"},
                    "concern": {"type": "string", "description": "用户关心的具体问题，如 '优化 掉帧'、'独狼 单人'、'外挂 匹配'"},
                    "aspect": {
                        "type": "string",
                        "enum": ["gameplay", "story", "visual", "performance", "online", "value"],
                        "description": "可选：限定评价方面",
                    },
                    "polarity": {
                        "type": "string",
                        "enum": ["positive", "negative"],
                        "description": "可选：限定正向或负向评论片段",
                    },
                    "topk": {"type": "integer", "description": "返回原话条数，默认 5"},
                },
                "required": ["game_query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compare_games_reviews",
            "description": "横向对比 2-4 款游戏的价格、联机属性、好评率、六方面口碑及针对关注点的玩家原话。",
            "parameters": {
                "type": "object",
                "properties": {
                    "games": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "要对比的 2-4 款游戏名称或 AppID",
                    },
                    "concern": {"type": "string", "description": "对比重点，如 '联机体验 优化'"},
                },
                "required": ["games"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_room_draft",
            "description": "当用户希望找人组队、建开黑房间或一起玩时，生成可一键创建组队房间的结构化草稿。",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "房间标题"},
                    "max_members": {"type": "integer", "description": "人数上限 2-4"},
                    "budget_usd": {"type": "number", "description": "成员预算上限（美元）"},
                    "schedule_slot": {
                        "type": "string",
                        "enum": ["morning", "afternoon", "evening", "late_night", "weekend", "flexible"],
                    },
                    "target_tags": {"type": "array", "items": {"type": "string"}},
                    "candidate_appids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title"],
            },
        },
    },
]


class ToolExecutor:
    """Runs tool calls against live catalog/service/RAG and records structured citations."""

    def __init__(self, user_context: Optional[dict] = None, retriever: Optional[RagRetriever] = None):
        self.svc = get_service()
        self.retriever = retriever or RagRetriever()
        self.user_context = user_context or {}
        self.ignored_appids: set[str] = set(self.user_context.get("ignored_appids") or [])
        self.owned_appids: set[str] = set(self.user_context.get("owned_appids") or [])
        self.cited_games: dict[str, dict] = {}
        self.cited_reviews: dict[tuple[str, str, str], dict] = {}
        self.room_draft: Optional[dict] = None
        self.tool_traces: list[dict] = []

    def _record_game(self, appid: str, extra: Optional[dict] = None) -> dict:
        appid = str(appid)
        g = self.svc.games.get(appid, {})
        card = {
            "appid": appid,
            "name": g.get("name") or (extra or {}).get("name") or appid,
            "zh_name": chinese_name(appid),
            "price_usd": g.get("price_usd"),
            "is_free": bool(g.get("is_free")),
            "coop": bool(g.get("coop")),
            "multiplayer": bool(g.get("multiplayer")),
            "positive_rate": g.get("positive_rate"),
            "review_total": g.get("review_total"),
            "tags": g.get("tags_list", [])[:6],
            "owned_by_user": appid in self.owned_appids,
        }
        if extra:
            for k in ("has_deep_review", "score", "reason"):
                if k in extra and extra[k] is not None:
                    card[k] = extra[k]
        self.cited_games[appid] = {**self.cited_games.get(appid, {}), **card}
        return self.cited_games[appid]

    def _record_review(self, appid: str, item: dict) -> None:
        key = (str(appid), str(item.get("recommendationid", "")), str(item.get("evidence", "")))
        g = self.svc.games.get(str(appid), {})
        self.cited_reviews[key] = {
            "appid": str(appid),
            "game_name": g.get("name", str(appid)),
            "aspect": item.get("aspect"),
            "aspect_name": ASPECT_LABELS.get(item.get("aspect", ""), item.get("aspect", "")),
            "polarity": item.get("polarity"),
            "recommendationid": str(item.get("recommendationid", "")),
            "model_score": item.get("model_score"),
            "evidence": item.get("evidence"),
        }

    def _resolve_game(self, game_query: str) -> Optional[dict]:
        q = str(game_query or "").strip()
        if not q:
            return None
        if q in self.svc.games:
            return self.svc.games[q]
        hits = self.svc.search(q, 3)
        if hits:
            return hits[0]
        try:
            rag_hits = self.retriever.search_games(q, topk=1)
            if rag_hits and rag_hits[0]["appid"] in self.svc.games:
                return self.svc.games[rag_hits[0]["appid"]]
        except RagIndexUnavailable:
            pass
        return None

    def _safe_digest(self, appid: str) -> Optional[dict]:
        try:
            return self.retriever.get_game_digest(appid)
        except RagIndexUnavailable:
            return None

    def _compact_absa(self, digest: Optional[dict]) -> list[dict]:
        if not digest or not digest.get("has_deep_review"):
            return []
        return [
            {
                "aspect": ax["aspect"],
                "name": ax["name"],
                "positive": ax["positive"],
                "negative": ax["negative"],
                "positive_share": round(ax["positive_share"], 3)
                if isinstance(ax.get("positive_share"), (int, float))
                else None,
            }
            for ax in digest.get("absa_summary", [])
            if ax.get("sample_total", 0) > 0
        ]

    # ------------------------------------------------------------------
    # Tool implementations
    # ------------------------------------------------------------------
    def search_games(
        self,
        query: str = "",
        genre: str = "",
        max_price_usd: Optional[float] = None,
        only_coop: bool = False,
        sort: str = "popular",
        limit: int = 8,
    ) -> dict:
        limit = max(1, min(12, int(limit or 8)))
        res = self.svc.catalog.search(
            q=query,
            genre=genre,
            max_price=max_price_usd,
            only_coop=bool(only_coop),
            sort=sort if sort in {"popular", "price_asc", "price_desc", "rating"} else "popular",
            page=1,
            page_size=limit + len(self.ignored_appids),
        )
        items = [g for g in res["items"] if g["appid"] not in self.ignored_appids][:limit]

        # If keyword substring search found few hits on descriptive query, supplement from FTS5 RAG profile index.
        if query.strip() and len(items) < min(4, limit):
            seen = {g["appid"] for g in items}
            try:
                rag_hits = self.retriever.search_games(
                    query,
                    max_price=max_price_usd,
                    only_coop=bool(only_coop),
                    topk=limit * 2,
                )
                genre_lower = genre.strip().lower()
                for rh in rag_hits:
                    aid = rh["appid"]
                    if aid in seen or aid in self.ignored_appids:
                        continue
                    g = self.svc.games.get(aid)
                    if not g:
                        continue
                    if genre_lower and not any(genre_lower == x.lower() for x in g.get("genres_list", [])):
                        continue
                    seen.add(aid)
                    items.append(
                        {
                            "appid": aid,
                            "name": g["name"],
                            "price_usd": g.get("price_usd"),
                            "is_free": g.get("is_free", 0),
                            "coop": g.get("coop", 0),
                            "multiplayer": g.get("multiplayer", 0),
                            "positive_rate": g.get("positive_rate"),
                            "review_total": g.get("review_total"),
                            "genres": g.get("genres_list", []),
                            "tags": g.get("tags_list", [])[:6],
                        }
                    )
                    if len(items) >= limit:
                        break
            except RagIndexUnavailable:
                pass

        out_items = []
        for g in items:
            digest = self._safe_digest(g["appid"])
            has_deep = bool(digest and digest.get("has_deep_review"))
            card = self._record_game(g["appid"], {"has_deep_review": has_deep})
            out_items.append(
                {
                    **card,
                    "genres": g.get("genres", g.get("genres_list", [])),
                    "absa_highlights": self._compact_absa(digest),
                }
            )
        return {"total_matched": res["total"], "items": out_items}

    def recommend_similar_games(
        self,
        game_query: str,
        topk: int = 6,
        only_coop: bool = False,
        max_price_usd: Optional[float] = None,
    ) -> dict:
        seed = self._resolve_game(game_query)
        if not seed:
            return {"error": f"未在目录中找到与 '{game_query}' 匹配的游戏"}
        topk = max(1, min(12, int(topk or 6)))
        rec = self.svc.recommend_by_game(seed["appid"], topk=30)
        self._record_game(seed["appid"])

        filtered = []
        for item in rec["items"]:
            aid = item["appid"]
            if aid in self.ignored_appids:
                continue
            if only_coop and not (item.get("coop") or item.get("multiplayer")):
                continue
            if max_price_usd is not None:
                p = item.get("price_usd")
                g = self.svc.games.get(aid, {})
                if not g.get("is_free") and (p is None or p > float(max_price_usd)):
                    continue
            digest = self._safe_digest(aid)
            has_deep = bool(digest and digest.get("has_deep_review"))
            self._record_game(aid, {"has_deep_review": has_deep, "score": item["score"], "reason": item["reason"]})
            filtered.append(
                {
                    "appid": aid,
                    "name": item["name"],
                    "zh_name": chinese_name(aid),
                    "score": item["score"],
                    "price_usd": item.get("price_usd"),
                    "coop": bool(item.get("coop") or item.get("multiplayer")),
                    "positive_rate": item.get("positive_rate"),
                    "shared_tags": item.get("shared_tags", [])[:5],
                    "reason": item["reason"],
                    "has_deep_review": has_deep,
                    "owned_by_user": aid in self.owned_appids,
                }
            )
            if len(filtered) >= topk:
                break

        return {
            "seed": {"appid": seed["appid"], "name": seed["name"], "zh_name": chinese_name(seed["appid"])},
            "items": filtered,
        }

    def get_game_review_evidence(
        self,
        game_query: str,
        concern: str = "",
        aspect: Optional[str] = None,
        polarity: Optional[str] = None,
        topk: int = 5,
    ) -> dict:
        game = self._resolve_game(game_query)
        if not game:
            return {"error": f"未在目录中找到与 '{game_query}' 匹配的游戏"}
        appid = game["appid"]
        topk = max(1, min(10, int(topk or 5)))

        digest = self._safe_digest(appid)
        has_deep = bool(digest and digest.get("has_deep_review"))
        card = self._record_game(appid, {"has_deep_review": has_deep})

        if not has_deep:
            return {
                "game": card,
                "has_deep_review": False,
                "can_collect_on_demand": True,
                "message": "该游戏暂未纳入 500 款深度中文评论样本，暂无六方面情感与原文证据索引，可在中文评价分析页发起最多 300 条按需采集。",
                "evidence": [],
            }

        try:
            evidence = self.retriever.search_evidence(
                appid,
                query=concern,
                aspect=aspect,
                polarity=polarity,
                topk=topk,
            )
        except RagIndexUnavailable:
            evidence = []

        for item in evidence:
            self._record_review(appid, item)

        return {
            "game": card,
            "has_deep_review": True,
            "absa_axes": self._compact_absa(digest),
            "topics_summary": digest.get("topics_summary", []) if digest else [],
            "evidence": [
                {
                    "aspect": e["aspect"],
                    "aspect_name": ASPECT_LABELS.get(e["aspect"], e["aspect"]),
                    "polarity": e["polarity"],
                    "recommendationid": e["recommendationid"],
                    "evidence": e["evidence"],
                }
                for e in evidence
            ],
        }

    def compare_games_reviews(self, games: list[str], concern: str = "") -> dict:
        results = []
        for g_query in (games or [])[:4]:
            results.append(self.get_game_review_evidence(g_query, concern=concern, topk=3))
        return {"concern": concern, "games": results}

    def propose_team_or_room_draft(
        self,
        title: str,
        max_members: int = 3,
        budget_usd: Optional[float] = None,
        schedule_slot: str = "evening",
        target_tags: Optional[list[str]] = None,
        candidate_appids: Optional[list[str]] = None,
    ) -> dict:
        valid_candidates = []
        for aid in (candidate_appids or [])[:5]:
            aid = str(aid).strip()
            if aid in self.svc.games:
                valid_candidates.append(self._record_game(aid))
        draft = {
            "title": (title or "Steam 联机开黑房").strip()[:60],
            "max_members": max(2, min(4, int(max_members or 3))),
            "budget_usd": budget_usd,
            "schedule_slot": schedule_slot
            if schedule_slot in {"morning", "afternoon", "evening", "late_night", "weekend", "flexible"}
            else "evening",
            "target_tags": [str(t).strip() for t in (target_tags or []) if str(t).strip()][:8],
            "candidates": valid_candidates,
        }
        self.room_draft = draft
        return {"ok": True, "room_draft": draft}

    def execute(self, name: str, arguments: dict[str, Any]) -> dict:
        dispatch = {
            "search_games": self.search_games,
            "recommend_similar_games": self.recommend_similar_games,
            "get_game_review_evidence": self.get_game_review_evidence,
            "compare_games_reviews": self.compare_games_reviews,
            "propose_team_or_room_draft": self.propose_team_or_room_draft,
        }
        fn = dispatch.get(name)
        if not fn:
            res = {"error": f"Unknown tool: {name}"}
        else:
            try:
                res = fn(**(arguments or {}))
            except TypeError as exc:
                res = {"error": f"Invalid arguments for {name}: {exc}"}
            except Exception as exc:
                res = {"error": f"Tool {name} failed: {exc}"}
        self.tool_traces.append({"name": name, "arguments": arguments or {}, "ok": "error" not in res})
        return res
