"""Community posts, personalized feed ranking, likes, and comments."""
import json
import math
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from db import get_conn
from models import create_user_notification, utc_now_iso
from rate_limit import require_rate_limit
from security import get_current_user, get_optional_user

router = APIRouter(tags=["community"])


class PostRequest(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    body: str = Field(min_length=1, max_length=5000)
    tags: list[str] = Field(default_factory=list, max_length=8)
    game_appid: Optional[str] = Field(default=None, max_length=20)


class CommentRequest(BaseModel):
    body: str = Field(min_length=1, max_length=1000)


class ReportRequest(BaseModel):
    reason: Literal["spam", "abuse", "harassment", "misinformation", "other"]
    details: str = Field(default="", max_length=1000)


class ResolveReportRequest(BaseModel):
    action: Literal["dismiss", "hide", "remove", "restore"]
    note: str = Field(default="", max_length=500)


class AdminPostStatusRequest(BaseModel):
    status: Literal["published", "hidden", "removed"]


class FeaturePostRequest(BaseModel):
    enabled: bool
    hours: int = Field(default=72, ge=1, le=720)
    weight: float = Field(default=25, ge=1, le=100)


def _admin_usernames() -> set[str]:
    raw = os.environ.get("PLAYMATE_ADMIN_USERNAMES", "").strip()
    if not raw:
        project_root = Path(__file__).resolve().parents[2]
        for env_path in (project_root / ".env", project_root.parent / ".env"):
            if not env_path.is_file():
                continue
            for line in env_path.read_text(encoding="utf-8-sig").splitlines():
                key, sep, value = line.partition("=")
                if sep and key.strip() == "PLAYMATE_ADMIN_USERNAMES":
                    raw = value.strip().strip("\"'")
                    break
            if raw:
                break
    return {name.strip().casefold() for name in raw.split(",") if name.strip()}


def _require_admin(user: dict = Depends(get_current_user)) -> dict:
    allowed = _admin_usernames()
    if not allowed:
        raise HTTPException(503, "服务端尚未配置管理员，请设置 PLAYMATE_ADMIN_USERNAMES")
    if str(user.get("username", "")).strip().casefold() not in allowed:
        raise HTTPException(403, "此操作仅限论坛管理员")
    return user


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


def _ensure_published_post(conn, post_id: int) -> None:
    if not conn.execute(
        "SELECT 1 FROM community_posts WHERE id=? AND status='published'", (post_id,)
    ).fetchone():
        raise HTTPException(404, "帖子不存在")


def _term_matches_text(term: str, text: str) -> bool:
    if re.fullmatch(r"[A-Za-z0-9_ +.-]+", term):
        return bool(re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, re.I))
    return term in text.casefold()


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
    now = datetime.now(timezone.utc)
    with get_conn() as conn:
        interests, games = _interest_terms(conn, user_id)
        rows = conn.execute(
            """SELECT p.*, u.username AS author_username, u.nickname AS author_nickname,
                      (SELECT COUNT(*) FROM community_likes l WHERE l.post_id=p.id) AS like_count,
                      (SELECT COUNT(*) FROM community_comments c WHERE c.post_id=p.id) AS comment_count,
                      EXISTS(SELECT 1 FROM community_likes ml WHERE ml.post_id=p.id AND ml.user_id=?) AS liked_by_me
               FROM community_posts p JOIN users u ON u.id=p.author_id
               WHERE p.status='published' AND (
                 p.id IN (SELECT recent.id FROM community_posts recent
                          WHERE recent.status='published' ORDER BY recent.created_at DESC LIMIT 500)
                 OR p.featured_until > ?
               )
               ORDER BY p.created_at DESC""",
            (user_id or -1, now.isoformat()),
        ).fetchall()

        ranked = []
        for row in rows:
            item = _serialize(row, bool(row["liked_by_me"]))
            item["game_name"] = games.get(str(item.get("game_appid") or ""), {}).get("name")
            age_hours = max(0.0, (now - _parse_date(item["created_at"])).total_seconds() / 3600)
            featured = bool(item.get("featured_until") and _parse_date(item["featured_until"]) > now)
            feature_weight = float(item.get("featured_weight") or 0) if featured else 0.0
            item["is_featured"] = featured
            for internal_field in ("status", "featured_by", "featured_at", "featured_weight"):
                item.pop(internal_field, None)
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
                matched = sum(
                    1
                    for term in interests
                    if term in content_tags or _term_matches_text(term, title_body)
                )
                score = matched * 2.4 + engagement * 0.45 + 1.6 * math.exp(-age_hours / 72)
            if sort in {"recommended", "hot"}:
                score += feature_weight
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


@router.post("/api/community/posts", dependencies=[Depends(require_rate_limit("community_write"))])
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


@router.post("/api/community/posts/{post_id}/like", dependencies=[Depends(require_rate_limit("community_write"))])
def toggle_like(post_id: int, user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        _ensure_published_post(conn, post_id)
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
        _ensure_published_post(conn, post_id)
        rows = conn.execute(
            """SELECT c.id,c.body,c.created_at,u.id AS author_id,u.username AS author_username,u.nickname AS author_nickname
               FROM community_comments c JOIN users u ON u.id=c.author_id WHERE c.post_id=?
               ORDER BY c.created_at DESC LIMIT ?""", (post_id, limit)
        ).fetchall()
    return {"items": [dict(row) for row in reversed(rows)]}


@router.post("/api/community/posts/{post_id}/comments", dependencies=[Depends(require_rate_limit("community_write"))])
def create_comment(post_id: int, body: CommentRequest, user: dict = Depends(get_current_user)):
    text = body.body.strip()
    if not text:
        raise HTTPException(422, "评论内容不能为空")
    with get_conn() as conn:
        _ensure_published_post(conn, post_id)
        cur = conn.execute(
            "INSERT INTO community_comments(post_id,author_id,body,created_at) VALUES(?,?,?,?)",
            (post_id, user["id"], text, utc_now_iso()),
        )
    return {"ok": True, "comment_id": cur.lastrowid}


@router.post(
    "/api/community/posts/{post_id}/report",
    dependencies=[Depends(require_rate_limit("community_write"))],
)
def report_post(post_id: int, body: ReportRequest, user: dict = Depends(get_current_user)):
    details = body.details.strip()
    with get_conn() as conn:
        post = conn.execute(
            "SELECT author_id,status FROM community_posts WHERE id=?", (post_id,)
        ).fetchone()
        if not post or post["status"] != "published":
            raise HTTPException(404, "帖子不存在或当前不可举报")
        if post["author_id"] == user["id"]:
            raise HTTPException(400, "不能举报自己的帖子")
        existing = conn.execute(
            "SELECT id FROM community_reports WHERE post_id=? AND reporter_id=? AND status='pending'",
            (post_id, user["id"]),
        ).fetchone()
        if existing:
            raise HTTPException(409, "你已提交过该帖子的待处理举报")
        cur = conn.execute(
            "INSERT INTO community_reports(post_id,reporter_id,reason,details,created_at) VALUES(?,?,?,?,?)",
            (post_id, user["id"], body.reason, details, utc_now_iso()),
        )
    return {"ok": True, "report_id": cur.lastrowid, "status": "pending"}


@router.get("/api/admin/community/posts")
def admin_list_posts(
    status: Literal["all", "published", "hidden", "removed"] = "all",
    q: str = Query("", max_length=200),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _admin: dict = Depends(_require_admin),
):
    clauses = []
    params: list = []
    if status != "all":
        clauses.append("p.status=?")
        params.append(status)
    if q.strip():
        escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        clauses.append(
            "(p.title LIKE ? ESCAPE '\\' OR p.body LIKE ? ESCAPE '\\' "
            "OR u.username LIKE ? ESCAPE '\\' OR u.nickname LIKE ? ESCAPE '\\')"
        )
        pattern = f"%{escaped}%"
        params.extend([pattern] * 4)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    with get_conn() as conn:
        total = conn.execute(
            "SELECT COUNT(*) FROM community_posts p JOIN users u ON u.id=p.author_id" + where,
            params,
        ).fetchone()[0]
        rows = conn.execute(
            """SELECT p.id,p.author_id,p.title,p.body,p.tags_json,p.game_appid,p.status,
                      p.featured_until,p.featured_weight,p.featured_at,p.created_at,p.updated_at,
                      u.username AS author_username,u.nickname AS author_nickname,
                      (SELECT COUNT(*) FROM community_likes l WHERE l.post_id=p.id) AS like_count,
                      (SELECT COUNT(*) FROM community_comments c WHERE c.post_id=p.id) AS comment_count,
                      (SELECT COUNT(*) FROM community_reports r WHERE r.post_id=p.id AND r.status='pending') AS pending_reports
               FROM community_posts p JOIN users u ON u.id=p.author_id""" + where +
            " ORDER BY p.created_at DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    items = []
    now = datetime.now(timezone.utc)
    for row in rows:
        item = dict(row)
        item["tags"] = _tags(item.pop("tags_json"))
        item["is_featured"] = bool(item["featured_until"] and _parse_date(item["featured_until"]) > now)
        items.append(item)
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.put("/api/admin/community/posts/{post_id}/status")
def admin_update_post_status(
    post_id: int,
    body: AdminPostStatusRequest,
    _admin: dict = Depends(_require_admin),
):
    status_labels = {"published": "已恢复发布", "hidden": "已隐藏", "removed": "已移除"}
    with get_conn() as conn:
        post = conn.execute(
            "SELECT author_id,title,status FROM community_posts WHERE id=?", (post_id,)
        ).fetchone()
        if not post:
            raise HTTPException(404, "帖子不存在")
        conn.execute(
            "UPDATE community_posts SET status=?,updated_at=? WHERE id=?",
            (body.status, utc_now_iso(), post_id),
        )
        if post["status"] != body.status:
            create_user_notification(
                conn,
                user_id=int(post["author_id"]),
                kind="post_moderation",
                title="帖子状态变更通知",
                body=f"你的社区帖子《{post['title']}》状态已由管理员调整为「{status_labels.get(body.status, body.status)}」。",
                related_type="community_post",
                related_id=post_id,
            )
    return {"ok": True, "post_id": post_id, "status": body.status}


@router.put("/api/admin/community/posts/{post_id}/feature")
def admin_feature_post(
    post_id: int,
    body: FeaturePostRequest,
    admin: dict = Depends(_require_admin),
):
    now = datetime.now(timezone.utc)
    if body.enabled:
        until = (now + timedelta(hours=body.hours)).isoformat()
        weight = body.weight
        featured_at = now.isoformat()
        featured_by = admin["id"]
    else:
        until = None
        weight = 0
        featured_at = None
        featured_by = None
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE community_posts SET featured_until=?,featured_weight=?,featured_by=?,featured_at=?,updated_at=? WHERE id=?",
            (until, weight, featured_by, featured_at, utc_now_iso(), post_id),
        )
        if not cur.rowcount:
            raise HTTPException(404, "帖子不存在")
    return {
        "ok": True,
        "post_id": post_id,
        "featured": body.enabled,
        "featured_until": until,
        "weight": weight,
    }


@router.get("/api/admin/community/reports")
def admin_list_reports(
    status: Literal["pending", "resolved", "dismissed", "all"] = "pending",
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _admin: dict = Depends(_require_admin),
):
    where = "" if status == "all" else "WHERE r.status=?"
    params = [] if status == "all" else [status]
    with get_conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM community_reports r " + where, params).fetchone()[0]
        rows = conn.execute(
            """SELECT r.id,r.post_id,r.reporter_id,r.reason,r.details,r.status,r.resolution_note,
                      r.created_at,r.resolved_at,r.resolved_by,
                      reporter.username AS reporter_username,reporter.nickname AS reporter_nickname,
                      p.title AS post_title,p.body AS post_body,p.status AS post_status,
                      author.username AS post_author_username,author.nickname AS post_author_nickname
               FROM community_reports r
               JOIN users reporter ON reporter.id=r.reporter_id
               JOIN community_posts p ON p.id=r.post_id
               JOIN users author ON author.id=p.author_id """ + where +
            " ORDER BY CASE r.status WHEN 'pending' THEN 0 ELSE 1 END,r.created_at ASC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    return {"items": [dict(row) for row in rows], "total": total, "limit": limit, "offset": offset}


@router.post("/api/admin/community/reports/{report_id}/resolve")
def admin_resolve_report(
    report_id: int,
    body: ResolveReportRequest,
    admin: dict = Depends(_require_admin),
):
    now = utc_now_iso()
    with get_conn() as conn:
        report = conn.execute(
            """SELECT r.post_id,r.reporter_id,r.status,p.author_id,p.title
               FROM community_reports r JOIN community_posts p ON p.id=r.post_id
               WHERE r.id=?""",
            (report_id,),
        ).fetchone()
        if not report:
            raise HTTPException(404, "举报记录不存在")
        if report["status"] != "pending":
            raise HTTPException(409, "该举报已处理")
        post_status = {
            "dismiss": None,
            "hide": "hidden",
            "remove": "removed",
            "restore": "published",
        }[body.action]
        note_text = body.note.strip()
        if post_status is not None:
            conn.execute(
                "UPDATE community_posts SET status=?,updated_at=? WHERE id=?",
                (post_status, now, report["post_id"]),
            )
            action_label = {"hide": "隐藏", "remove": "移除", "restore": "恢复发布"}[body.action]
            create_user_notification(
                conn,
                user_id=int(report["author_id"]),
                kind="post_moderation",
                title="帖子审核处理通知",
                body=f"你的社区帖子《{report['title']}》经举报审核已被管理员{action_label}。{('说明：' + note_text) if note_text else ''}",
                related_type="community_post",
                related_id=int(report["post_id"]),
            )
        report_status = "dismissed" if body.action == "dismiss" else "resolved"
        reporter_msg = {
            "dismiss": f"你提交的帖子举报（#{report_id}）经管理员审核暂未构成违规。",
            "hide": f"你提交的帖子举报（#{report_id}）已处理：管理员已隐藏对应帖子。",
            "remove": f"你提交的帖子举报（#{report_id}）已处理：管理员已移除对应帖子。",
            "restore": f"你提交的帖子举报（#{report_id}）已结案：管理员已恢复对应帖子。",
        }[body.action]
        if note_text:
            reporter_msg += f" 备注：{note_text}"
        create_user_notification(
            conn,
            user_id=int(report["reporter_id"]),
            kind="report_result",
            title="帖子举报处理反馈",
            body=reporter_msg,
            related_type="community_report",
            related_id=report_id,
        )
        conn.execute(
            """UPDATE community_reports SET status=?,resolution_note=?,resolved_by=?,resolved_at=?
               WHERE id=?""",
            (report_status, note_text, admin["id"], now, report_id),
        )
    return {
        "ok": True,
        "report_id": report_id,
        "status": report_status,
        "action": body.action,
        "post_status": post_status,
    }
