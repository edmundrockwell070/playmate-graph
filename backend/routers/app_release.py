"""Player app release metadata and administrator publishing endpoints."""
import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from db import get_conn
from models import utc_now_iso
from routers.community import _require_admin

router = APIRouter(prefix="/api/app", tags=["app-release"])
admin_router = APIRouter(tags=["app-release-admin"])
VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,31}$")


class ReleaseRequest(BaseModel):
    version: str = Field(min_length=1, max_length=32)
    notes: str = Field(default="", max_length=2000)
    apk_url: Optional[str] = Field(default=None, max_length=500)


def _release_payload(row) -> dict:
    if not row:
        return {"version": "1.0.0", "notes": "", "apk_url": None, "published_at": None}
    return {
        "id": int(row["id"]),
        "version": row["version"],
        "notes": row["notes"],
        "apk_url": row["apk_url"],
        "published_at": row["published_at"],
    }


@router.get("/version")
def current_release():
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id,version,notes,apk_url,published_at FROM app_releases WHERE is_current=1 ORDER BY id DESC LIMIT 1"
        ).fetchone()
    return {"ok": True, "data": _release_payload(row)}


@router.get("/releases")
def public_release_history(limit: int = Query(50, ge=1, le=100)):
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT id,version,notes,apk_url,published_at
               FROM app_releases ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    return {"ok": True, "data": {"items": [dict(row) for row in rows]}}


@admin_router.get("/api/admin/app/releases")
def list_releases(
    limit: int = Query(20, ge=1, le=100),
    _admin: dict = Depends(_require_admin),
):
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT id,version,notes,apk_url,published_at,is_current
               FROM app_releases ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    return {"items": [dict(row) for row in rows]}


@admin_router.post("/api/admin/app/releases")
def publish_release(body: ReleaseRequest, admin: dict = Depends(_require_admin)):
    version = body.version.strip()
    if not VERSION_RE.fullmatch(version):
        raise HTTPException(422, "版本号只能包含字母、数字、点、下划线和短横线")
    notes = body.notes.strip()
    apk_url = body.apk_url.strip() if body.apk_url else None
    if apk_url and not apk_url.startswith(("http://", "https://", "/")):
        raise HTTPException(422, "APK 地址必须是 http(s) URL 或站内路径")
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute("UPDATE app_releases SET is_current=0 WHERE is_current=1")
        cur = conn.execute(
            """INSERT INTO app_releases(version,notes,apk_url,published_by,published_at,is_current)
               VALUES(?,?,?,?,?,1)""",
            (version, notes, apk_url, admin["id"], now),
        )
        row = conn.execute(
            "SELECT id,version,notes,apk_url,published_at FROM app_releases WHERE id=?",
            (cur.lastrowid,),
        ).fetchone()
    return {"ok": True, "data": _release_payload(row)}
