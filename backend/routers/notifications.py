"""Official user notifications for moderation feedback and system notices."""
from fastapi import APIRouter, Depends, HTTPException, Query

from db import get_conn
from models import utc_now_iso
from security import get_current_user

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


def _serialize_notification(row) -> dict:
    return {
        "id": int(row["id"]),
        "kind": row["kind"],
        "title": row["title"],
        "body": row["body"],
        "related_type": row["related_type"],
        "related_id": row["related_id"],
        "is_read": bool(row["is_read"]),
        "created_at": row["created_at"],
        "read_at": row["read_at"],
    }


@router.get("")
def list_notifications(
    unread_only: bool = Query(False),
    limit: int = Query(50, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
):
    user_id = int(current_user["id"])
    where = "WHERE user_id=? AND is_read=0" if unread_only else "WHERE user_id=?"
    with get_conn() as conn:
        unread_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM user_notifications WHERE user_id=? AND is_read=0",
                (user_id,),
            ).fetchone()[0]
        )
        rows = conn.execute(
            f"""SELECT id, kind, title, body, related_type, related_id, is_read, created_at, read_at
                FROM user_notifications {where}
                ORDER BY id DESC LIMIT ?""",
            (user_id, limit),
        ).fetchall()
    return {
        "ok": True,
        "data": {
            "items": [_serialize_notification(row) for row in rows],
            "unread_count": unread_count,
        },
    }


@router.post("/{notification_id}/read")
def mark_notification_read(
    notification_id: int,
    current_user: dict = Depends(get_current_user),
):
    user_id = int(current_user["id"])
    now = utc_now_iso()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, is_read FROM user_notifications WHERE id=? AND user_id=?",
            (notification_id, user_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "通知不存在")
        if not row["is_read"]:
            conn.execute(
                "UPDATE user_notifications SET is_read=1, read_at=? WHERE id=? AND user_id=?",
                (now, notification_id, user_id),
            )
        unread_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM user_notifications WHERE user_id=? AND is_read=0",
                (user_id,),
            ).fetchone()[0]
        )
    return {"ok": True, "data": {"id": notification_id, "unread_count": unread_count}}


@router.post("/read-all")
def mark_all_notifications_read(current_user: dict = Depends(get_current_user)):
    user_id = int(current_user["id"])
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            "UPDATE user_notifications SET is_read=1, read_at=? WHERE user_id=? AND is_read=0",
            (now, user_id),
        )
    return {"ok": True, "data": {"unread_count": 0}}
