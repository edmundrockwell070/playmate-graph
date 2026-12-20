"""Friend requests, direct messaging, and chat moderation reports."""
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from db import get_conn
from models import create_user_notification, utc_now_iso
from rate_limit import require_rate_limit
from routers.community import _admin_usernames, _require_admin
from security import get_current_user

router = APIRouter(prefix="/api/social", tags=["social"])
admin_router = APIRouter(tags=["social-admin"])


class FriendRequestResponse(BaseModel):
    action: Literal["accept", "decline"]


class FriendRequestCreate(BaseModel):
    user_id: int = Field(ge=1)


class MessageRequest(BaseModel):
    body: str = Field(min_length=1, max_length=1000)


class MessageReportRequest(BaseModel):
    reason: Literal["spam", "abuse", "harassment", "threat", "other"]
    details: str = Field(default="", max_length=1000)


class ResolveMessageReportRequest(BaseModel):
    action: Literal["dismiss", "warn", "ban"]
    note: str = Field(default="", max_length=500)
    duration_hours: int = Field(default=24, ge=1, le=8760)


def _pair(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


def _user_payload(row, include_steam: bool = False) -> dict:
    return {
        "id": int(row["id"]),
        "username": row["username"],
        "nickname": row["nickname"],
        "steam_id": row["steam_id"] if (include_steam and "steam_id" in row.keys()) else None,
    }


@router.get("/users")
def search_users(
    q: str = Query(min_length=1, max_length=50),
    current_user: dict = Depends(get_current_user),
):
    term = q.strip()
    if not term:
        return {"ok": True, "data": {"items": []}}
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    like = f"%{escaped}%"
    numeric_id = int(term) if (term.isascii() and term.isdigit()) else -1
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT u.id,u.username,u.nickname,u.steam_id,
                      f.status AS friendship_status,f.requested_by
               FROM users u
               LEFT JOIN friendships f
                 ON f.user_low=MIN(u.id,?) AND f.user_high=MAX(u.id,?)
               WHERE u.id<>? AND u.is_demo=0
                 AND (u.username LIKE ? ESCAPE '\\' COLLATE NOCASE
                      OR u.nickname LIKE ? ESCAPE '\\' COLLATE NOCASE
                      OR u.steam_id = ?
                      OR (? GLOB '[0-9]*' AND u.id=?))
               ORDER BY CASE WHEN u.id=? THEN 0
                             WHEN u.username=? COLLATE NOCASE THEN 1
                             WHEN u.nickname=? COLLATE NOCASE THEN 2
                             WHEN u.steam_id=? THEN 3 ELSE 4 END,
                        u.nickname COLLATE NOCASE,u.id
               LIMIT 20""",
            (
                current_user["id"], current_user["id"], current_user["id"],
                like, like, term, term, numeric_id,
                numeric_id, term, term, term,
            ),
        ).fetchall()
    items = []
    for row in rows:
        state = row["friendship_status"]
        if state == "accepted":
            relation = "friend"
        elif state == "pending" and int(row["requested_by"]) == int(current_user["id"]):
            relation = "outgoing"
        elif state == "pending":
            relation = "incoming"
        else:
            relation = "none"
        items.append({**_user_payload(row, include_steam=(relation == "friend")), "relationship": relation})
    return {"ok": True, "data": {"items": items}}


@router.get("/summary")
def social_summary(current_user: dict = Depends(get_current_user)):
    user_id = int(current_user["id"])
    with get_conn() as conn:
        friends = conn.execute(
            """SELECT u.id,u.username,u.nickname,
                      (SELECT COUNT(*) FROM direct_messages m
                       WHERE m.sender_id=u.id AND m.recipient_id=? AND m.read_at IS NULL) AS unread_count
               FROM friendships f
               JOIN users u ON u.id=CASE WHEN f.user_low=? THEN f.user_high ELSE f.user_low END
               WHERE (f.user_low=? OR f.user_high=?) AND f.status='accepted'
               ORDER BY u.nickname COLLATE NOCASE,u.id""",
            (user_id, user_id, user_id, user_id),
        ).fetchall()
        incoming_rows = conn.execute(
            """SELECT u.id,u.username,u.nickname,f.updated_at
               FROM friendships f
               JOIN users u ON u.id=CASE WHEN f.user_low=? THEN f.user_high ELSE f.user_low END
               WHERE (f.user_low=? OR f.user_high=?) AND f.status='pending' AND f.requested_by<>?
               ORDER BY f.updated_at DESC""",
            (user_id, user_id, user_id, user_id),
        ).fetchall()
        outgoing_rows = conn.execute(
            """SELECT u.id,u.username,u.nickname,f.updated_at
               FROM friendships f
               JOIN users u ON u.id=CASE WHEN f.user_low=? THEN f.user_high ELSE f.user_low END
               WHERE (f.user_low=? OR f.user_high=?) AND f.status='pending' AND f.requested_by=?
               ORDER BY f.updated_at DESC""",
            (user_id, user_id, user_id, user_id),
        ).fetchall()
    return {
        "ok": True,
        "data": {
            "friends": [{**_user_payload(row), "unread_count": int(row["unread_count"])} for row in friends],
            "incoming": [_user_payload(row) for row in incoming_rows],
            "outgoing": [_user_payload(row) for row in outgoing_rows],
        },
    }


@router.post("/friend-requests", dependencies=[Depends(require_rate_limit("social_write"))])
def send_friend_request(
    body: FriendRequestCreate,
    current_user: dict = Depends(get_current_user),
):
    target_id = body.user_id
    user_id = int(current_user["id"])
    if target_id == user_id:
        raise HTTPException(400, "不能添加自己为好友")
    low, high = _pair(user_id, target_id)
    now = utc_now_iso()
    with get_conn() as conn:
        target = conn.execute("SELECT id,is_demo FROM users WHERE id=?", (target_id,)).fetchone()
        if not target or target["is_demo"]:
            raise HTTPException(404, "找不到可添加的用户")
        friendship = conn.execute(
            "SELECT status,requested_by FROM friendships WHERE user_low=? AND user_high=?",
            (low, high),
        ).fetchone()
        if friendship and friendship["status"] == "accepted":
            return {"ok": True, "data": {"relationship": "friend", "message": "你们已经是好友"}}
        if friendship and friendship["status"] == "pending":
            relation = "outgoing" if int(friendship["requested_by"]) == user_id else "incoming"
            message = "好友申请已发送，等待对方通过" if relation == "outgoing" else "对方已向你发送申请，请到好友列表处理"
            return {"ok": True, "data": {"relationship": relation, "message": message}}
        if friendship:
            conn.execute(
                "UPDATE friendships SET requested_by=?,status='pending',created_at=?,updated_at=? WHERE user_low=? AND user_high=?",
                (user_id, now, now, low, high),
            )
        else:
            conn.execute(
                "INSERT INTO friendships(user_low,user_high,requested_by,status,created_at,updated_at) VALUES(?,?,?,'pending',?,?)",
                (low, high, user_id, now, now),
            )
    return {"ok": True, "data": {"relationship": "outgoing", "message": "好友申请已发送，等待对方通过"}}


@router.put("/friend-requests/{other_user_id}", dependencies=[Depends(require_rate_limit("social_write"))])
def respond_friend_request(
    other_user_id: int,
    body: FriendRequestResponse,
    current_user: dict = Depends(get_current_user),
):
    user_id = int(current_user["id"])
    if other_user_id == user_id:
        raise HTTPException(400, "无效的好友申请")
    low, high = _pair(user_id, other_user_id)
    now = utc_now_iso()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT requested_by,status FROM friendships WHERE user_low=? AND user_high=?",
            (low, high),
        ).fetchone()
        if not row or row["status"] != "pending" or int(row["requested_by"]) == user_id:
            raise HTTPException(404, "没有待处理的好友申请")
        status = "accepted" if body.action == "accept" else "declined"
        conn.execute(
            "UPDATE friendships SET status=?,updated_at=? WHERE user_low=? AND user_high=?",
            (status, now, low, high),
        )
    message = "已添加好友，现在可以开始聊天" if status == "accepted" else "已拒绝好友申请"
    return {"ok": True, "data": {"relationship": status, "message": message}}


def _require_friend(conn, user_id: int, other_user_id: int) -> None:
    low, high = _pair(user_id, other_user_id)
    row = conn.execute(
        "SELECT status FROM friendships WHERE user_low=? AND user_high=?", (low, high)
    ).fetchone()
    if not row or row["status"] != "accepted":
        raise HTTPException(403, "只有互相通过好友申请后才能聊天")


@router.get("/friends/{friend_id}/messages")
def list_messages(
    friend_id: int,
    after_id: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
):
    user_id = int(current_user["id"])
    if friend_id == user_id:
        raise HTTPException(400, "不能与自己聊天")
    with get_conn() as conn:
        _require_friend(conn, user_id, friend_id)
        if after_id:
            rows = conn.execute(
                """SELECT id,sender_id,recipient_id,body,created_at FROM direct_messages
                   WHERE id>? AND ((sender_id=? AND recipient_id=?) OR (sender_id=? AND recipient_id=?))
                   ORDER BY id ASC LIMIT ?""",
                (after_id, user_id, friend_id, friend_id, user_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT id,sender_id,recipient_id,body,created_at FROM direct_messages
                   WHERE (sender_id=? AND recipient_id=?) OR (sender_id=? AND recipient_id=?)
                   ORDER BY id DESC LIMIT ?""",
                (user_id, friend_id, friend_id, user_id, limit),
            ).fetchall()
            rows = list(reversed(rows))
        conn.execute(
            "UPDATE direct_messages SET read_at=? WHERE sender_id=? AND recipient_id=? AND read_at IS NULL",
            (utc_now_iso(), friend_id, user_id),
        )
    return {
        "ok": True,
        "data": {
            "items": [
                {"id": int(row["id"]), "sender_id": int(row["sender_id"]), "body": row["body"], "created_at": row["created_at"]}
                for row in rows
            ]
        },
    }


@router.post("/friends/{friend_id}/messages", dependencies=[Depends(require_rate_limit("social_write"))])
def send_message(
    friend_id: int,
    body: MessageRequest,
    current_user: dict = Depends(get_current_user),
):
    user_id = int(current_user["id"])
    text = body.body.strip()
    if not text:
        raise HTTPException(422, "消息内容不能为空")
    if friend_id == user_id:
        raise HTTPException(400, "不能给自己发送消息")
    now = utc_now_iso()
    with get_conn() as conn:
        _require_friend(conn, user_id, friend_id)
        cur = conn.execute(
            "INSERT INTO direct_messages(sender_id,recipient_id,body,created_at) VALUES(?,?,?,?)",
            (user_id, friend_id, text, now),
        )
        message_id = int(cur.lastrowid)
    return {"ok": True, "data": {"id": message_id, "sender_id": user_id, "body": text, "created_at": now}}


@router.post("/messages/{message_id}/report", dependencies=[Depends(require_rate_limit("social_write"))])
def report_message(
    message_id: int,
    body: MessageReportRequest,
    current_user: dict = Depends(get_current_user),
):
    reporter_id = int(current_user["id"])
    details = body.details.strip()
    with get_conn() as conn:
        message = conn.execute(
            "SELECT id,sender_id,recipient_id,body,created_at FROM direct_messages WHERE id=?",
            (message_id,),
        ).fetchone()
        if not message:
            raise HTTPException(404, "聊天消息不存在")
        if int(message["sender_id"]) == reporter_id:
            raise HTTPException(400, "不能举报自己发送的消息")
        if int(message["recipient_id"]) != reporter_id:
            raise HTTPException(403, "只能举报发送给自己的聊天消息")
        existing = conn.execute(
            "SELECT id FROM direct_message_reports WHERE message_id=? AND reporter_id=? AND status='pending'",
            (message_id, reporter_id),
        ).fetchone()
        if existing:
            raise HTTPException(409, "你已提交过该消息的待处理举报")
        cur = conn.execute(
            """INSERT INTO direct_message_reports
               (message_id,reporter_id,reported_user_id,reason,details,created_at)
               VALUES(?,?,?,?,?,?)""",
            (message_id, reporter_id, int(message["sender_id"]), body.reason, details, utc_now_iso()),
        )
    return {"ok": True, "report_id": int(cur.lastrowid), "status": "pending"}


@admin_router.get("/api/admin/social/reports")
def admin_list_message_reports(
    status: Literal["pending", "resolved", "dismissed", "all"] = "pending",
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _admin: dict = Depends(_require_admin),
):
    where = "" if status == "all" else "WHERE r.status=?"
    params = [] if status == "all" else [status]
    with get_conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM direct_message_reports r " + where, params).fetchone()[0]
        rows = conn.execute(
            """SELECT r.id,r.message_id,r.reporter_id,r.reported_user_id,r.reason,r.details,
                      r.status,r.resolution_note,r.created_at,r.resolved_at,r.resolved_by,
                      r.message_body,r.message_created_at,
                      reporter.username AS reporter_username,reporter.nickname AS reporter_nickname,
                      target.username AS reported_username,target.nickname AS reported_nickname,
                      target.warning_count,target.banned_until,target.ban_reason
               FROM (
                    SELECT r.*,m.body AS message_body,m.created_at AS message_created_at
                    FROM direct_message_reports r
                    JOIN direct_messages m ON m.id=r.message_id
               ) r
               JOIN users reporter ON reporter.id=r.reporter_id
               JOIN users target ON target.id=r.reported_user_id """ + where +
            " ORDER BY CASE r.status WHEN 'pending' THEN 0 ELSE 1 END,r.created_at ASC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    return {"items": [dict(row) for row in rows], "total": total, "limit": limit, "offset": offset}


@admin_router.post("/api/admin/social/reports/{report_id}/resolve")
def admin_resolve_message_report(
    report_id: int,
    body: ResolveMessageReportRequest,
    admin: dict = Depends(_require_admin),
):
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    with get_conn() as conn:
        report = conn.execute(
            """SELECT r.id,r.status,r.reporter_id,r.reported_user_id,u.username,u.warning_count
               FROM direct_message_reports r JOIN users u ON u.id=r.reported_user_id
               WHERE r.id=?""",
            (report_id,),
        ).fetchone()
        if not report:
            raise HTTPException(404, "聊天举报记录不存在")
        if report["status"] != "pending":
            raise HTTPException(409, "该聊天举报已处理")
        if report["username"].casefold() in _admin_usernames():
            raise HTTPException(400, "不能处罚管理员账号")
        report_status = "dismissed" if body.action == "dismiss" else "resolved"
        note_text = body.note.strip()
        expires_at = None
        if body.action == "warn":
            new_warnings = int(report["warning_count"] or 0) + 1
            conn.execute(
                """UPDATE users SET warning_count=warning_count+1,last_warning_note=?,last_warning_at=?
                   WHERE id=?""",
                (note_text, now_iso, report["reported_user_id"]),
            )
            action = "warning"
            create_user_notification(
                conn,
                user_id=int(report["reported_user_id"]),
                kind="warning",
                title="官方警告通知",
                body=f"你因私信举报审核收到管理员警告（累计 {new_warnings} 次）。说明：{note_text or '请遵守社区规范，文明交流。'}",
                related_type="dm_report",
                related_id=report_id,
            )
            reporter_msg = f"你提交的聊天举报（#{report_id}）已审核处理：已对被举报账号发出官方警告。"
        elif body.action == "ban":
            expires_at = (now + timedelta(hours=body.duration_hours)).isoformat()
            conn.execute(
                "UPDATE users SET banned_until=?,ban_reason=? WHERE id=?",
                (expires_at, note_text, report["reported_user_id"]),
            )
            action = "ban"
            create_user_notification(
                conn,
                user_id=int(report["reported_user_id"]),
                kind="ban",
                title="账号限时封禁通知",
                body=f"你的账号因私信违规被封禁 {body.duration_hours} 小时（至 {expires_at}）。说明：{note_text or '请遵守社区规范。'}",
                related_type="dm_report",
                related_id=report_id,
            )
            reporter_msg = f"你提交的聊天举报（#{report_id}）已审核处理：已对被举报账号执行限时封禁（{body.duration_hours} 小时）。"
        else:
            action = None
            reporter_msg = f"你提交的聊天举报（#{report_id}）经管理员审核暂未构成违规。{('备注：' + note_text) if note_text else ''}"
        if action:
            conn.execute(
                """INSERT INTO user_moderation_actions
                   (user_id,admin_id,action,reason,duration_hours,expires_at,created_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (report["reported_user_id"], admin["id"], action, note_text,
                 body.duration_hours if action == "ban" else None, expires_at, now_iso),
            )
        create_user_notification(
            conn,
            user_id=int(report["reporter_id"]),
            kind="report_result",
            title="聊天举报处理反馈",
            body=reporter_msg,
            related_type="dm_report",
            related_id=report_id,
        )
        conn.execute(
            """UPDATE direct_message_reports
               SET status=?,resolution_note=?,resolved_by=?,resolved_at=? WHERE id=?""",
            (report_status, note_text, admin["id"], now_iso, report_id),
        )
    return {
        "ok": True,
        "report_id": report_id,
        "status": report_status,
        "action": body.action,
        "user_id": int(report["reported_user_id"]),
        "banned_until": expires_at,
    }


@admin_router.get("/api/admin/social/users")
def admin_list_social_users(
    q: str = Query("", max_length=100),
    status: Literal["all", "banned", "warned"] = "all",
    limit: int = Query(100, ge=1, le=200),
    _admin: dict = Depends(_require_admin),
):
    clauses = ["u.is_demo=0"]
    params: list = []
    if q.strip():
        escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        clauses.append("(u.username LIKE ? ESCAPE '\\' OR u.nickname LIKE ? ESCAPE '\\')")
        params.extend([pattern, pattern])
    if status == "banned":
        clauses.append("u.banned_until IS NOT NULL AND u.banned_until > ?")
        params.append(utc_now_iso())
    elif status == "warned":
        clauses.append("u.warning_count > 0")
    where = " AND ".join(clauses)
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT u.id,u.username,u.nickname,u.warning_count,u.last_warning_note,
                      u.last_warning_at,u.banned_until,u.ban_reason,u.created_at
               FROM users u WHERE """ + where + " ORDER BY u.banned_until DESC,u.warning_count DESC,u.id DESC LIMIT ?",
            [*params, limit],
        ).fetchall()
    return {"items": [dict(row) for row in rows]}


@admin_router.post("/api/admin/social/users/{user_id}/unban")
def admin_unban_social_user(user_id: int, admin: dict = Depends(_require_admin)):
    now = utc_now_iso()
    with get_conn() as conn:
        user = conn.execute("SELECT id,username FROM users WHERE id=?", (user_id,)).fetchone()
        if not user:
            raise HTTPException(404, "用户不存在")
        if user["username"].casefold() in _admin_usernames():
            raise HTTPException(400, "管理员账号无需解封")
        conn.execute("UPDATE users SET banned_until=NULL,ban_reason='' WHERE id=?", (user_id,))
        conn.execute(
            """INSERT INTO user_moderation_actions
               (user_id,admin_id,action,reason,created_at) VALUES(?,?,?,?,?)""",
            (user_id, admin["id"], "unban", "管理员手动解封", now),
        )
        create_user_notification(
            conn,
            user_id=user_id,
            kind="unban",
            title="账号解封通知",
            body="你的账号已被管理员手动解除封禁，现在可以正常登录和使用社交功能。",
            related_type="user",
            related_id=user_id,
        )
    return {"ok": True, "user_id": user_id, "message": "账号已解封"}
