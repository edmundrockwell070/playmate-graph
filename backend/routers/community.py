"""Community posts, personalized feed ranking, likes, and comments."""
import json
import math
import re
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from db import get_conn
from models import utc_now_iso
from security import get_current_user, get_optional_user

router = APIRouter(tags=["community"])


class PostRequest(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    body: str = Field(min_length=1, max_length=5000)
    tags: list[str] = Field(default_factory=list, max_length=8)
    game_appid: Optional[str] = Field(default=None, max_length=20)


class CommentRequest(BaseModel):
    body: str = Field(min_length=1, max_length=1000)


def _tags(raw: str) -> list[str]:
    try:
        value = json.loads(raw or "[]")
        return value if isinstance(value, list) else []
    except (TypeError, ValueError):
        return []


def _serialize(row, liked: bool = False, score: Optional[float] = None) -> dict:
    post = dict(row)
    post["tags"] = _tags(post.pop("tags_json", "[]"))
    post["liked_by_me"] = bool(liked)
    if score is not None:
        post["recommendation_score"] = round(score, 3)
    return post


def _parse_date(value: str) -> datetime:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    except (ValueError, AttributeError):
        return datetime.now(timezone.utc)


def _interest_terms(conn, user_id: Optional[int]) -> tuple[set[str], dict]:
    if user_id is None:
        return set(), {}
    row = conn.execute(
        "SELECT liked_tags_json FROM user_preferences WHERE user_id = ?", (user_id,)
    ).fetchone()
    interests = {str(tag).strip().casefold() for tag in _tags(row["liked_tags_json"] if row else "[]") if str(tag).strip()}
    owned = conn.execute(
        "SELECT appid FROM user_game_states WHERE user_id=? AND status IN ('owned','wishlist')",
        (user_id,),
    ).fetchall()
    try:
        from service import get_service
        games = get_service().games
    except Exception:
        games = {}
    for game_row in owned:
        game = games.get(str(game_row["appid"]), {})
        interests.update(str(tag).casefold() for tag in game.get("tags_list", []))
    return interests, games


@router.get("/api/community/feed")
def community_feed(
    sort: Literal["recommended", "latest", "hot"] = "recommended",
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0),
    user: Optional[dict] = Depends(get_optional_user),
):
    """Return an interest-ranked feed, chronological feed, or hot feed for browsing."""
    user_id = user["id"] if user else None
    with get_conn() as conn:
        interests, games = _interest_terms(conn, user_id)
        rows = conn.execute(
            """SELECT p.*, u.username AS author_username, u.nickname AS author_nickname,
                      (SELECT COUNT(*) FROM community_likes l WHERE l.post_id=p.id) AS like_count,
                      (SELECT COUNT(*) FROM community_comments c WHERE c.post_id=p.id) AS comment_count,
                      EXISTS(SELECT 1 FROM community_likes ml WHERE ml.post_id=p.id AND ml.user_id=?) AS liked_by_me
               FROM community_posts p JOIN users u ON u.id=p.author_id
               ORDER BY p.created_at DESC LIMIT 500""",
            (user_id or -1,),
        ).fetchall()

        ranked = []
        now = datetime.now(timezone.utc)
        for row in rows:
            item = _serialize(row, bool(row["liked_by_me"]))
            item["game_name"] = games.get(str(item.get("game_appid") or ""), {}).get("name")
            age_hours = max(0.0, (now - _parse_date(item["created_at"])).total_seconds() / 3600)
            engagement = math.log1p(int(item["like_count"]) * 2 + int(item["comment_count"]) * 3)
            if sort == "latest":
                score = -age_hours
            elif sort == "hot":
                score = engagement * 3 - age_hours * 0.025
            else:
                game = games.get(str(item.get("game_appid") or ""), {})
                content_tags = {str(t).casefold() for t in item["tags"]}
                content_tags.update(str(t).casefold() for t in game.get("tags_list", []))
                title_body = item["title"] + " " + item["body"]
                matched = sum(1 for term in interests if term in content_tags or re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", title_body, re.I))
                score = matched * 2.4 + engagement * 0.45 + 1.6 * math.exp(-age_hours / 72)
            ranked.append((score, item))

        ranked.sort(key=lambda pair: (pair[0], pair[1]["created_at"], pair[1]["id"]), reverse=True)
        total = len(ranked)
        selected = ranked[offset:offset + limit]
        return {
            "items": [{**item, "recommendation_score": round(score, 3)} for score, item in selected],
            "total": total,
            "sort": sort,
            "offset": offset,
            "limit": limit,
            "ranking": "兴趣标签 + 互动热度 + 新鲜度" if sort == "recommended" else sort,
        }


@router.post("/api/community/posts")
def create_post(body: PostRequest, user: dict = Depends(get_current_user)):
    title, text = body.title.strip(), body.body.strip()
    if not title or not text:
        raise HTTPException(422, "标题和正文不能为空")
    tags = list(dict.fromkeys(tag.strip()[:30] for tag in body.tags if tag.strip()))[:8]
    if body.game_appid:
        from service import get_service
        if str(body.game_appid) not in get_service().games:
            raise HTTPException(404, "关联游戏不在项目目录中")
    now = utc_now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO community_posts(author_id,title,body,tags_json,game_appid,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            (user["id"], title, text, json.dumps(tags, ensure_ascii=False), body.game_appid, now, now),
        )
        post_id = cur.lastrowid
    return {"ok": True, "post_id": post_id}


@router.delete("/api/community/posts/{post_id}")
def delete_post(post_id: int, user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM community_posts WHERE id=? AND author_id=?", (post_id, user["id"]))
        if not cur.rowcount:
            exists = conn.execute("SELECT 1 FROM community_posts WHERE id=?", (post_id,)).fetchone()
            raise HTTPException(404 if not exists else 403, "帖子不存在或无权删除")
    return {"ok": True}


@router.post("/api/community/posts/{post_id}/like")
def toggle_like(post_id: int, user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        if not conn.execute("SELECT 1 FROM community_posts WHERE id=?", (post_id,)).fetchone():
            raise HTTPException(404, "帖子不存在")
        row = conn.execute("SELECT 1 FROM community_likes WHERE post_id=? AND user_id=?", (post_id, user["id"])).fetchone()
        if row:
            conn.execute("DELETE FROM community_likes WHERE post_id=? AND user_id=?", (post_id, user["id"]))
            liked = False
        else:
            conn.execute("INSERT INTO community_likes(post_id,user_id,created_at) VALUES(?,?,?)", (post_id, user["id"], utc_now_iso()))
            liked = True
        count = conn.execute("SELECT COUNT(*) FROM community_likes WHERE post_id=?", (post_id,)).fetchone()[0]
    return {"ok": True, "liked": liked, "like_count": count}


@router.get("/api/community/posts/{post_id}/comments")
def list_comments(post_id: int, limit: int = Query(50, ge=1, le=100)):
    with get_conn() as conn:
        if not conn.execute("SELECT 1 FROM community_posts WHERE id=?", (post_id,)).fetchone():
            raise HTTPException(404, "帖子不存在")
        rows = conn.execute(
            """SELECT c.id,c.body,c.created_at,u.id AS author_id,u.username AS author_username,u.nickname AS author_nickname
               FROM community_comments c JOIN users u ON u.id=c.author_id WHERE c.post_id=?
               ORDER BY c.created_at DESC LIMIT ?""", (post_id, limit)
        ).fetchall()
    return {"items": [dict(row) for row in reversed(rows)]}


@router.post("/api/community/posts/{post_id}/comments")
def create_comment(post_id: int, body: CommentRequest, user: dict = Depends(get_current_user)):
    text = body.body.strip()
    if not text:
        raise HTTPException(422, "评论内容不能为空")
    with get_conn() as conn:
        if not conn.execute("SELECT 1 FROM community_posts WHERE id=?", (post_id,)).fetchone():
            raise HTTPException(404, "帖子不存在")
        cur = conn.execute(
            "INSERT INTO community_comments(post_id,author_id,body,created_at) VALUES(?,?,?,?)",
            (post_id, user["id"], text, utc_now_iso()),
        )
    return {"ok": True, "comment_id": cur.lastrowid}
