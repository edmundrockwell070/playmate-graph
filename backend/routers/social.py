"""Friend requests and friend-only direct messaging."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from db import get_conn
from models import utc_now_iso
from rate_limit import require_rate_limit
from security import get_current_user

router = APIRouter(prefix="/api/social", tags=["social"])


class FriendRequestResponse(BaseModel):
    action: Literal["accept", "decline"]


class FriendRequestCreate(BaseModel):
    user_id: int = Field(ge=1)


class MessageRequest(BaseModel):
    body: str = Field(min_length=1, max_length=1000)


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
