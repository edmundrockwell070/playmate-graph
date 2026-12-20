"""Pydantic schemas and SQLite repository operations for user profiles and game states."""
import json
import sqlite3
from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, Field

VALID_SLOTS = ("morning", "afternoon", "evening", "late_night", "weekend", "flexible")
VALID_ASPECTS = ("gameplay", "story", "visual", "performance", "online", "value")
VALID_GAME_STATUSES = ("owned", "wishlist", "ignored")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------
class RegisterRequest(BaseModel):
    account: str = Field(min_length=3, max_length=256, description="用户名、17位SteamID64或Steam主页链接")
    password: str = Field(min_length=6, max_length=128)
    nickname: Optional[str] = Field(default=None, max_length=40)
    active_slot: Literal["morning", "afternoon", "evening", "late_night", "weekend", "flexible"] = "evening"
    bio: str = Field(default="", max_length=200)
    steam_account: Optional[str] = Field(default=None, max_length=256, description="可选：注册用户名时顺便绑定SteamID")


class LoginRequest(BaseModel):
    account: str = Field(min_length=1, max_length=256, description="用户名或已绑定的17位SteamID64")
    password: str = Field(min_length=1, max_length=128)


class UpdateProfileRequest(BaseModel):
    nickname: Optional[str] = Field(default=None, min_length=1, max_length=40)
    active_slot: Optional[Literal["morning", "afternoon", "evening", "late_night", "weekend", "flexible"]] = None
    bio: Optional[str] = Field(default=None, max_length=200)


class UpdatePreferencesRequest(BaseModel):
    liked_tags: Optional[list[str]] = Field(default=None, max_length=30)
    budget_usd: Optional[float] = Field(default=None, ge=0, le=1000)
    avoid_aspects: Optional[list[Literal["gameplay", "story", "visual", "performance", "online", "value"]]] = None


class BindSteamRequest(BaseModel):
    account: str = Field(min_length=1, max_length=256, description="17位SteamID64或Steam个人主页链接")


class RebindSteamRequest(BaseModel):
    account: str = Field(min_length=1, max_length=256, description="新的17位SteamID64或Steam个人主页链接")
    replace_steam_library: bool = True


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


class SteamSyncRequest(BaseModel):
    account: Optional[str] = Field(default=None, max_length=256)


class CloneDemoRequest(BaseModel):
    synthetic_uid: str = Field(default="synthetic-u00007", min_length=1, max_length=64)
    replace_demo_owned: bool = True


class GameStateRequest(BaseModel):
    status: Literal["owned", "wishlist", "ignored"]
    playtime_minutes: int = Field(default=0, ge=0, le=10_000_000)


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------
def _safe_json_list(raw: Optional[str]) -> list:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except ValueError:
        return []


def _row_to_user_dict(row: sqlite3.Row, *, include_moderation: bool = False) -> dict:
    user = {
        "id": row["id"],
        "username": row["username"],
        "steam_id": row["steam_id"],
        "nickname": row["nickname"],
        "active_slot": row["active_slot"],
        "bio": row["bio"],
        "is_demo": bool(row["is_demo"]),
        "created_at": row["created_at"],
    }
    if include_moderation:
        keys = set(row.keys())
        banned_until = row["banned_until"] if "banned_until" in keys else None
        user["moderation"] = {
            "warning_count": int(row["warning_count"] or 0) if "warning_count" in keys else 0,
            "last_warning_note": row["last_warning_note"] if "last_warning_note" in keys else "",
            "last_warning_at": row["last_warning_at"] if "last_warning_at" in keys else None,
            "banned_until": banned_until,
            "ban_reason": row["ban_reason"] if "ban_reason" in keys else "",
        }
    return user


def serialize_user_bundle(conn: sqlite3.Connection, user_row: sqlite3.Row) -> dict:
    user = _row_to_user_dict(user_row, include_moderation=True)
    pref_row = conn.execute(
        "SELECT liked_tags_json, budget_usd, avoid_aspects_json, updated_at "
        "FROM user_preferences WHERE user_id = ?",
        (user["id"],),
    ).fetchone()
    if pref_row:
        preferences = {
            "liked_tags": _safe_json_list(pref_row["liked_tags_json"]),
            "budget_usd": pref_row["budget_usd"],
            "avoid_aspects": _safe_json_list(pref_row["avoid_aspects_json"]),
            "updated_at": pref_row["updated_at"],
        }
    else:
        preferences = {
            "liked_tags": [],
            "budget_usd": None,
            "avoid_aspects": [],
            "updated_at": None,
        }

    counts = {"owned": 0, "wishlist": 0, "ignored": 0}
    for count_row in conn.execute(
        "SELECT status, COUNT(*) AS cnt FROM user_game_states WHERE user_id = ? GROUP BY status",
        (user["id"],),
    ).fetchall():
        counts[count_row["status"]] = count_row["cnt"]

    return {
        **user,
        "preferences": preferences,
        "game_counts": counts,
    }


def steam_profile_url(steam_id: Optional[str]) -> Optional[str]:
    return f"https://steamcommunity.com/profiles/{steam_id}" if steam_id else None


def serialize_public_user_profile(
    conn: sqlite3.Connection,
    user_row: sqlite3.Row,
    catalog_games: Optional[dict] = None,
) -> dict:
    bundle = serialize_user_bundle(conn, user_row)
    bundle["steam_profile_url"] = steam_profile_url(bundle.get("steam_id"))
    games = catalog_games or {}
    owned_rows = list_user_game_states(conn, bundle["id"], status="owned")
    coop_games = []
    for row in owned_rows:
        aid = row["appid"]
        g = games.get(aid)
        if g and (g.get("coop") or g.get("multiplayer")):
            coop_games.append(
                {
                    "appid": aid,
                    "name": g["name"],
                    "playtime_hours": round((row["playtime_minutes"] or 0) / 60, 1),
                    "tags": g.get("tags_list", [])[:4],
                }
            )
            if len(coop_games) >= 8:
                break
    bundle["sample_coop_games"] = coop_games
    return bundle


# ---------------------------------------------------------------------------
# Repository operations
# ---------------------------------------------------------------------------
def get_user_row_by_id(conn: sqlite3.Connection, user_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def get_user_by_id(
    conn: sqlite3.Connection, user_id: int, *, include_moderation: bool = False
) -> Optional[dict]:
    row = get_user_row_by_id(conn, user_id)
    return _row_to_user_dict(row, include_moderation=include_moderation) if row else None


def get_user_row_by_username(conn: sqlite3.Connection, username: str) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


def get_user_row_by_steam_id(conn: sqlite3.Connection, steam_id: str) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM users WHERE steam_id = ?", (steam_id,)).fetchone()


def get_user_row_by_login_account(
    conn: sqlite3.Connection, username_or_steam: str, parsed_steam_id: Optional[str] = None
) -> Optional[sqlite3.Row]:
    if parsed_steam_id:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? OR steam_id = ?",
            (username_or_steam, parsed_steam_id),
        ).fetchone()
        if row:
            return row
    return conn.execute("SELECT * FROM users WHERE username = ?", (username_or_steam,)).fetchone()


def create_user(
    conn: sqlite3.Connection,
    *,
    username: str,
    password_hash: str,
    nickname: str,
    steam_id: Optional[str] = None,
    active_slot: str = "evening",
    bio: str = "",
    is_demo: bool = False,
) -> sqlite3.Row:
    now = utc_now_iso()
    cursor = conn.execute(
        """
        INSERT INTO users (username, steam_id, nickname, password_hash, active_slot, bio, is_demo, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (username, steam_id, nickname, password_hash, active_slot, bio, 1 if is_demo else 0, now),
    )
    user_id = cursor.lastrowid
    conn.execute(
        """
        INSERT INTO user_preferences (user_id, liked_tags_json, budget_usd, avoid_aspects_json, updated_at)
        VALUES (?, '[]', NULL, '[]', ?)
        """,
        (user_id, now),
    )
    return get_user_row_by_id(conn, user_id)


def update_user_profile(
    conn: sqlite3.Connection,
    user_id: int,
    *,
    nickname: Optional[str] = None,
    active_slot: Optional[str] = None,
    bio: Optional[str] = None,
) -> sqlite3.Row:
    updates = []
    params: list = []
    if nickname is not None:
        updates.append("nickname = ?")
        params.append(nickname.strip())
    if active_slot is not None:
        updates.append("active_slot = ?")
        params.append(active_slot)
    if bio is not None:
        updates.append("bio = ?")
        params.append(bio.strip())
    if updates:
        params.append(user_id)
        conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", params)
    return get_user_row_by_id(conn, user_id)


def update_user_preferences(
    conn: sqlite3.Connection,
    user_id: int,
    *,
    liked_tags: Optional[list[str]] = None,
    budget_usd: Optional[float] = None,
    clear_budget: bool = False,
    avoid_aspects: Optional[list[str]] = None,
) -> None:
    now = utc_now_iso()
    row = conn.execute("SELECT * FROM user_preferences WHERE user_id = ?", (user_id,)).fetchone()
    if not row:
        conn.execute(
            "INSERT INTO user_preferences (user_id, liked_tags_json, budget_usd, avoid_aspects_json, updated_at) "
            "VALUES (?, '[]', NULL, '[]', ?)",
            (user_id, now),
        )
        row = conn.execute("SELECT * FROM user_preferences WHERE user_id = ?", (user_id,)).fetchone()

    next_tags = (
        json.dumps([t.strip() for t in liked_tags if t.strip()], ensure_ascii=False)
        if liked_tags is not None
        else row["liked_tags_json"]
    )
    next_budget = None if clear_budget else (budget_usd if budget_usd is not None else row["budget_usd"])
    next_avoid = (
        json.dumps(avoid_aspects, ensure_ascii=False)
        if avoid_aspects is not None
        else row["avoid_aspects_json"]
    )
    conn.execute(
        """
        UPDATE user_preferences
        SET liked_tags_json = ?, budget_usd = ?, avoid_aspects_json = ?, updated_at = ?
        WHERE user_id = ?
        """,
        (next_tags, next_budget, next_avoid, now, user_id),
    )


def bind_user_steam_id(conn: sqlite3.Connection, user_id: int, steam_id: str) -> None:
    conn.execute("UPDATE users SET steam_id = ? WHERE id = ?", (steam_id, user_id))


def unbind_user_steam_id(
    conn: sqlite3.Connection, user_id: int, *, clear_steam_library: bool = True
) -> None:
    conn.execute("UPDATE users SET steam_id = NULL WHERE id = ?", (user_id,))
    if clear_steam_library:
        conn.execute(
            "DELETE FROM user_game_states WHERE user_id = ? AND status = 'owned' AND source = 'steam'",
            (user_id,),
        )


def update_user_password(conn: sqlite3.Connection, user_id: int, password_hash: str) -> None:
    conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id))


def upsert_owned_library(
    conn: sqlite3.Connection,
    user_id: int,
    library: dict[str, int],
    *,
    source: str,
    replace_source: Optional[str] = None,
) -> int:
    now = utc_now_iso()
    if replace_source:
        conn.execute(
            "DELETE FROM user_game_states WHERE user_id = ? AND status = 'owned' AND source = ?",
            (user_id, replace_source),
        )
    rows = [
        (user_id, str(appid), "owned", max(0, int(playtime)), source, now)
        for appid, playtime in library.items()
    ]
    conn.executemany(
        """
        INSERT INTO user_game_states (user_id, appid, status, playtime_minutes, source, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, appid) DO UPDATE SET
            status = CASE
                WHEN user_game_states.status = 'ignored' THEN 'ignored'
                ELSE excluded.status
            END,
            playtime_minutes = MAX(user_game_states.playtime_minutes, excluded.playtime_minutes),
            source = excluded.source,
            updated_at = excluded.updated_at
        """,
        rows,
    )
    return len(rows)


def set_user_game_state(
    conn: sqlite3.Connection,
    user_id: int,
    appid: str,
    status: str,
    playtime_minutes: int = 0,
    source: str = "manual",
) -> None:
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO user_game_states (user_id, appid, status, playtime_minutes, source, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, appid) DO UPDATE SET
            status = excluded.status,
            playtime_minutes = CASE
                WHEN excluded.playtime_minutes > 0 THEN excluded.playtime_minutes
                ELSE user_game_states.playtime_minutes
            END,
            source = excluded.source,
            updated_at = excluded.updated_at
        """,
        (user_id, str(appid), status, playtime_minutes, source, now),
    )


def delete_user_game_state(conn: sqlite3.Connection, user_id: int, appid: str) -> bool:
    cur = conn.execute(
        "DELETE FROM user_game_states WHERE user_id = ? AND appid = ?",
        (user_id, str(appid)),
    )
    return cur.rowcount > 0


def list_user_game_states(
    conn: sqlite3.Connection, user_id: int, status: Optional[str] = None
) -> list[dict]:
    if status:
        rows = conn.execute(
            "SELECT appid, status, playtime_minutes, source, updated_at "
            "FROM user_game_states WHERE user_id = ? AND status = ? "
            "ORDER BY playtime_minutes DESC, updated_at DESC",
            (user_id, status),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT appid, status, playtime_minutes, source, updated_at "
            "FROM user_game_states WHERE user_id = ? "
            "ORDER BY status ASC, playtime_minutes DESC, updated_at DESC",
            (user_id,),
        ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# AI chat session & message persistence
# ---------------------------------------------------------------------------
def create_ai_session(conn: sqlite3.Connection, user_id: Optional[int], title: str = "新对话") -> dict:
    now = utc_now_iso()
    clean_title = (title or "新对话").strip()[:40] or "新对话"
    cur = conn.execute(
        "INSERT INTO ai_sessions (user_id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
        (user_id, clean_title, now, now),
    )
    row = conn.execute("SELECT * FROM ai_sessions WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def get_ai_session(conn: sqlite3.Connection, session_id: int) -> Optional[dict]:
    row = conn.execute("SELECT * FROM ai_sessions WHERE id = ?", (session_id,)).fetchone()
    return dict(row) if row else None


def list_ai_sessions(conn: sqlite3.Connection, user_id: int, limit: int = 30) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM ai_sessions WHERE user_id = ? ORDER BY updated_at DESC, id DESC LIMIT ?",
        (user_id, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def delete_ai_session(conn: sqlite3.Connection, session_id: int, user_id: int) -> bool:
    cur = conn.execute(
        "DELETE FROM ai_sessions WHERE id = ? AND user_id = ?",
        (session_id, user_id),
    )
    return cur.rowcount > 0


def append_ai_message(
    conn: sqlite3.Connection,
    session_id: int,
    role: str,
    content: str,
    *,
    cited_games: Optional[list] = None,
    cited_reviews: Optional[list] = None,
    room_draft: Optional[dict] = None,
    tool_traces: Optional[list] = None,
) -> dict:
    now = utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO ai_messages (
            session_id, role, content, cited_games_json, cited_reviews_json,
            room_draft_json, tool_traces_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            session_id,
            role,
            content,
            json.dumps(cited_games or [], ensure_ascii=False),
            json.dumps(cited_reviews or [], ensure_ascii=False),
            json.dumps(room_draft, ensure_ascii=False) if room_draft is not None else None,
            json.dumps(tool_traces or [], ensure_ascii=False),
            now,
        ),
    )
    conn.execute("UPDATE ai_sessions SET updated_at = ? WHERE id = ?", (now, session_id))
    row = conn.execute("SELECT * FROM ai_messages WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_ai_message(row)


def _row_to_ai_message(row: sqlite3.Row) -> dict:
    draft_raw = row["room_draft_json"]
    try:
        room_draft = json.loads(draft_raw) if draft_raw else None
    except ValueError:
        room_draft = None
    return {
        "id": row["id"],
        "session_id": row["session_id"],
        "role": row["role"],
        "content": row["content"],
        "cited_games": _safe_json_list(row["cited_games_json"]),
        "cited_reviews": _safe_json_list(row["cited_reviews_json"]),
        "room_draft": room_draft,
        "tool_traces": _safe_json_list(row["tool_traces_json"]),
        "created_at": row["created_at"],
    }


def list_ai_messages(conn: sqlite3.Connection, session_id: int, limit: int = 50) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM ai_messages WHERE session_id = ? ORDER BY id ASC LIMIT ?",
        (session_id, limit),
    ).fetchall()
    return [_row_to_ai_message(r) for r in rows]


# ---------------------------------------------------------------------------
# Team rooms, candidates, live voting, and majority lock confirmation
# ---------------------------------------------------------------------------
def _row_to_room(row: sqlite3.Row) -> dict:
    meetup = None
    if "meetup_json" in row.keys() and row["meetup_json"]:
        try:
            parsed = json.loads(row["meetup_json"])
            if isinstance(parsed, dict):
                meetup = parsed
        except ValueError:
            meetup = None
    return {
        "id": row["id"],
        "title": row["title"],
        "owner_id": row["owner_id"],
        "max_members": row["max_members"],
        "budget_usd": row["budget_usd"],
        "schedule_slot": row["schedule_slot"],
        "target_tags": _safe_json_list(row["target_tags_json"]),
        "description": row["description"],
        "status": row["status"],
        "locked_appid": row["locked_appid"],
        "meetup": meetup,
        "is_public": True,
        "join_policy": "instant",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def update_room_meetup(conn: sqlite3.Connection, room_id: int, meetup: dict) -> None:
    now = utc_now_iso()
    conn.execute(
        "UPDATE team_rooms SET meetup_json = ?, updated_at = ? WHERE id = ?",
        (json.dumps(meetup, ensure_ascii=False), now, room_id),
    )


def create_team_room(
    conn: sqlite3.Connection,
    *,
    owner_id: int,
    title: str,
    max_members: int = 4,
    budget_usd: Optional[float] = None,
    schedule_slot: str = "evening",
    target_tags: Optional[list[str]] = None,
    description: str = "",
) -> dict:
    now = utc_now_iso()
    clean_tags = [t.strip() for t in (target_tags or []) if t and t.strip()][:8]
    cur = conn.execute(
        """
        INSERT INTO team_rooms (
            title, owner_id, max_members, budget_usd, schedule_slot,
            target_tags_json, description, status, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'recruiting', ?, ?)
        """,
        (
            title.strip()[:60],
            owner_id,
            max_members,
            budget_usd,
            schedule_slot,
            json.dumps(clean_tags, ensure_ascii=False),
            description.strip()[:300],
            now,
            now,
        ),
    )
    room_id = cur.lastrowid
    conn.execute(
        "INSERT INTO team_room_members (room_id, user_id, role, joined_at) VALUES (?, ?, 'owner', ?)",
        (room_id, owner_id, now),
    )
    owner = get_user_by_id(conn, owner_id)
    append_room_message(
        conn,
        room_id,
        sender_id=None,
        msg_type="system",
        content=f"{owner['nickname'] if owner else '房主'} 创建了公开组队房间「{title.strip()[:60]}」",
    )
    row = conn.execute("SELECT * FROM team_rooms WHERE id = ?", (room_id,)).fetchone()
    return _row_to_room(row)


def get_room_row(conn: sqlite3.Connection, room_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM team_rooms WHERE id = ?", (room_id,)).fetchone()


def list_team_rooms(
    conn: sqlite3.Connection,
    *,
    status: Optional[str] = None,
    schedule_slot: Optional[str] = None,
    tag: Optional[str] = None,
    max_budget: Optional[float] = None,
    has_space: bool = False,
    member_user_id: Optional[int] = None,
) -> list[dict]:
    rows = conn.execute(
        """
        SELECT r.*, u.nickname AS owner_nickname, u.username AS owner_username,
               (SELECT COUNT(*) FROM team_room_members m WHERE m.room_id = r.id) AS member_count
        FROM team_rooms r
        JOIN users u ON u.id = r.owner_id
        ORDER BY CASE r.status WHEN 'voting' THEN 0 WHEN 'recruiting' THEN 1 WHEN 'locked' THEN 2 ELSE 3 END,
                 r.updated_at DESC, r.id DESC
        """
    ).fetchall()

    my_rooms: set[int] = set()
    if member_user_id is not None:
        my_rooms = {
            r["room_id"]
            for r in conn.execute(
                "SELECT room_id FROM team_room_members WHERE user_id = ?", (member_user_id,)
            ).fetchall()
        }

    tag_lower = (tag or "").strip().lower()
    out = []
    for row in rows:
        if status and row["status"] != status:
            continue
        if schedule_slot and row["schedule_slot"] != schedule_slot:
            continue
        if max_budget is not None and row["budget_usd"] is not None and row["budget_usd"] > max_budget:
            continue
        if has_space and row["member_count"] >= row["max_members"]:
            continue
        if member_user_id is not None and row["id"] not in my_rooms:
            continue
        tags = _safe_json_list(row["target_tags_json"])
        if tag_lower and not any(tag_lower in t.lower() for t in tags):
            continue
        item = _row_to_room(row)
        item["owner_nickname"] = row["owner_nickname"]
        item["owner_username"] = row["owner_username"]
        item["member_count"] = row["member_count"]
        out.append(item)
    return out


def get_room_members_detailed(conn: sqlite3.Connection, room_id: int) -> list[dict]:
    rows = conn.execute(
        """
        SELECT m.user_id, m.role, m.joined_at,
               u.username, u.nickname, u.steam_id, u.active_slot, u.bio, u.is_demo,
               p.liked_tags_json, p.budget_usd, p.avoid_aspects_json
        FROM team_room_members m
        JOIN users u ON u.id = m.user_id
        LEFT JOIN user_preferences p ON p.user_id = u.id
        WHERE m.room_id = ?
        ORDER BY CASE m.role WHEN 'owner' THEN 0 ELSE 1 END, m.joined_at ASC
        """,
        (room_id,),
    ).fetchall()

    members = []
    for row in rows:
        states = list_user_game_states(conn, row["user_id"])
        owned_map = {s["appid"]: s["playtime_minutes"] for s in states if s["status"] == "owned"}
        ignored_set = {s["appid"] for s in states if s["status"] == "ignored"}
        members.append(
            {
                "user_id": row["user_id"],
                "username": row["username"],
                "nickname": row["nickname"],
                "steam_id": row["steam_id"],
                "active_slot": row["active_slot"],
                "bio": row["bio"],
                "is_demo": bool(row["is_demo"]),
                "role": row["role"],
                "joined_at": row["joined_at"],
                "liked_tags": _safe_json_list(row["liked_tags_json"]),
                "budget_usd": row["budget_usd"],
                "avoid_aspects": _safe_json_list(row["avoid_aspects_json"]),
                "owned_count": len(owned_map),
                "owned_map": owned_map,
                "ignored_set": ignored_set,
            }
        )
    return members


def join_team_room_instant(conn: sqlite3.Connection, room_id: int, user_id: int) -> str:
    """Join a public room directly without approval. Returns 'joined' or 'already_member'."""
    existing = conn.execute(
        "SELECT id FROM team_room_members WHERE room_id = ? AND user_id = ?",
        (room_id, user_id),
    ).fetchone()
    if existing:
        return "already_member"
    now = utc_now_iso()
    conn.execute(
        "INSERT INTO team_room_members (room_id, user_id, role, joined_at) VALUES (?, ?, 'member', ?)",
        (room_id, user_id, now),
    )
    conn.execute("UPDATE team_rooms SET updated_at = ? WHERE id = ?", (now, room_id))
    user = get_user_by_id(conn, user_id)
    append_room_message(
        conn,
        room_id,
        sender_id=None,
        msg_type="system",
        content=f"{user['nickname'] if user else '新成员'} 加入了房间",
    )
    return "joined"


def add_room_candidate(
    conn: sqlite3.Connection,
    room_id: int,
    appid: str,
    *,
    added_by: Optional[int],
    source: str = "manual",
    reason: str = "",
) -> bool:
    now = utc_now_iso()
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO room_candidates (room_id, appid, added_by, source, reason, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (room_id, str(appid), added_by, source, reason.strip()[:240], now),
    )
    if cur.rowcount > 0:
        conn.execute(
            """
            UPDATE team_rooms
            SET status = CASE WHEN status = 'recruiting' THEN 'voting' ELSE status END,
                updated_at = ?
            WHERE id = ?
            """,
            (now, room_id),
        )
    return cur.rowcount > 0


def set_room_vote(
    conn: sqlite3.Connection,
    room_id: int,
    appid: str,
    user_id: int,
    score: int,
) -> None:
    now = utc_now_iso()
    if score == 0:
        conn.execute(
            "DELETE FROM room_votes WHERE room_id = ? AND appid = ? AND user_id = ?",
            (room_id, str(appid), user_id),
        )
    else:
        conn.execute(
            """
            INSERT INTO room_votes (room_id, appid, user_id, score, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(room_id, appid, user_id) DO UPDATE SET
                score = excluded.score,
                updated_at = excluded.updated_at
            """,
            (room_id, str(appid), user_id, score, now),
        )
    conn.execute("UPDATE team_rooms SET updated_at = ? WHERE id = ?", (now, room_id))


def list_room_candidates_with_votes(conn: sqlite3.Connection, room_id: int) -> list[dict]:
    cands = conn.execute(
        """
        SELECT c.appid, c.added_by, c.source, c.reason, c.created_at, u.nickname AS added_by_name
        FROM room_candidates c
        LEFT JOIN users u ON u.id = c.added_by
        WHERE c.room_id = ?
        ORDER BY c.id ASC
        """,
        (room_id,),
    ).fetchall()
    vote_rows = conn.execute(
        """
        SELECT v.appid, v.user_id, v.score, v.updated_at, u.nickname
        FROM room_votes v
        JOIN users u ON u.id = v.user_id
        WHERE v.room_id = ?
        ORDER BY v.updated_at ASC
        """,
        (room_id,),
    ).fetchall()
    votes_by_app: dict[str, list[dict]] = {}
    for vr in vote_rows:
        votes_by_app.setdefault(vr["appid"], []).append(dict(vr))

    out = []
    for c in cands:
        vlist = votes_by_app.get(c["appid"], [])
        up = sum(1 for v in vlist if v["score"] == 1)
        down = sum(1 for v in vlist if v["score"] == -1)
        out.append(
            {
                "appid": c["appid"],
                "added_by": c["added_by"],
                "added_by_name": c["added_by_name"],
                "source": c["source"],
                "reason": c["reason"],
                "created_at": c["created_at"],
                "upvotes": up,
                "downvotes": down,
                "net_score": up - down,
                "votes": vlist,
            }
        )
    out.sort(key=lambda x: (-x["net_score"], -x["upvotes"], x["appid"]))
    return out


def get_active_lock_proposal(conn: sqlite3.Connection, room_id: int) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM room_lock_proposals WHERE room_id = ? AND status = 'pending' ORDER BY id DESC LIMIT 1",
        (room_id,),
    ).fetchone()


def get_latest_lock_proposal(conn: sqlite3.Connection, room_id: int) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM room_lock_proposals WHERE room_id = ? ORDER BY id DESC LIMIT 1",
        (room_id,),
    ).fetchone()


def auto_agree_demo_members(
    conn: sqlite3.Connection,
    proposal_id: int,
    proposer_id: int,
    members: list[dict],
) -> int:
    """Automatically record 'agree' for demo/bot accounts other than the proposer."""
    now = utc_now_iso()
    inserted = 0
    for m in members:
        if m.get("is_demo") and m["user_id"] != proposer_id:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO room_lock_responses (proposal_id, user_id, agree, responded_at)
                VALUES (?, ?, 1, ?)
                """,
                (proposal_id, m["user_id"], now),
            )
            inserted += cur.rowcount
    return inserted


def serialize_lock_proposal(
    conn: sqlite3.Connection,
    proposal_row: Optional[sqlite3.Row],
    members: list[dict],
) -> Optional[dict]:
    if not proposal_row:
        return None
    proposer_id = proposal_row["proposer_id"]
    member_map = {m["user_id"]: m for m in members}
    others = [m for m in members if m["user_id"] != proposer_id]
    real_others = [m for m in others if not m.get("is_demo")]
    voting_pool = real_others if real_others else others
    other_ids = {m["user_id"] for m in others}
    pool_ids = {m["user_id"] for m in voting_pool}
    other_count = len(voting_pool)
    needed_agree = (other_count // 2) + 1 if other_count > 0 else 0

    resp_rows = conn.execute(
        """
        SELECT r.user_id, r.agree, r.responded_at, u.nickname, u.is_demo
        FROM room_lock_responses r
        JOIN users u ON u.id = r.user_id
        WHERE r.proposal_id = ?
        ORDER BY r.responded_at ASC
        """,
        (proposal_row["id"],),
    ).fetchall()

    responses = []
    agree_count = 0
    disagree_count = 0
    responded_ids = set()
    for r in resp_rows:
        if r["user_id"] not in other_ids:
            continue
        responded_ids.add(r["user_id"])
        agree = bool(r["agree"])
        if r["user_id"] in pool_ids:
            if agree:
                agree_count += 1
            else:
                disagree_count += 1
        responses.append(
            {
                "user_id": r["user_id"],
                "nickname": r["nickname"],
                "agree": agree,
                "is_demo": bool(r["is_demo"]),
                "responded_at": r["responded_at"],
            }
        )

    pending_voters = [
        {"user_id": m["user_id"], "nickname": m["nickname"]}
        for m in voting_pool
        if m["user_id"] not in responded_ids
    ]
    proposer = member_map.get(proposer_id) or get_user_by_id(conn, proposer_id)

    return {
        "id": proposal_row["id"],
        "room_id": proposal_row["room_id"],
        "appid": proposal_row["appid"],
        "proposer_id": proposer_id,
        "proposer_nickname": proposer["nickname"] if proposer else str(proposer_id),
        "status": proposal_row["status"],
        "other_count": other_count,
        "needed_agree": needed_agree,
        "agree_count": agree_count,
        "disagree_count": disagree_count,
        "pending_voters": pending_voters,
        "responses": responses,
        "created_at": proposal_row["created_at"],
        "resolved_at": proposal_row["resolved_at"],
    }


def evaluate_lock_proposal(
    conn: sqlite3.Connection,
    proposal_row: sqlite3.Row,
    members: list[dict],
    game_name: str,
) -> dict:
    """Resolve pending lock proposal if >50% of remaining human members (or bots if no humans) agree."""
    if proposal_row["status"] != "pending":
        return serialize_lock_proposal(conn, proposal_row, members)

    now = utc_now_iso()
    room_id = proposal_row["room_id"]
    proposer_id = proposal_row["proposer_id"]
    others = [m for m in members if m["user_id"] != proposer_id]
    real_others = [m for m in others if not m.get("is_demo")]
    voting_pool = real_others if real_others else others
    pool_ids = {m["user_id"] for m in voting_pool}
    other_count = len(voting_pool)

    if len(members) < 2 or proposer_id not in {m["user_id"] for m in members}:
        conn.execute(
            "UPDATE room_lock_proposals SET status = 'cancelled', resolved_at = ? WHERE id = ?",
            (now, proposal_row["id"]),
        )
        updated = conn.execute("SELECT * FROM room_lock_proposals WHERE id = ?", (proposal_row["id"],)).fetchone()
        return serialize_lock_proposal(conn, updated, members)

    auto_agree_demo_members(conn, proposal_row["id"], proposer_id, members)

    resp_rows = conn.execute(
        "SELECT user_id, agree FROM room_lock_responses WHERE proposal_id = ?",
        (proposal_row["id"],),
    ).fetchall()
    agree_count = sum(1 for r in resp_rows if r["user_id"] in pool_ids and r["agree"] == 1)
    disagree_count = sum(1 for r in resp_rows if r["user_id"] in pool_ids and r["agree"] == 0)

    if agree_count * 2 > other_count:
        conn.execute(
            "UPDATE room_lock_proposals SET status = 'approved', resolved_at = ? WHERE id = ?",
            (now, proposal_row["id"]),
        )
        conn.execute(
            "UPDATE team_rooms SET status = 'locked', locked_appid = ?, updated_at = ? WHERE id = ?",
            (proposal_row["appid"], now, room_id),
        )
        append_room_message(
            conn,
            room_id,
            sender_id=None,
            msg_type="system",
            content=f"《{game_name}》已获过半其余队员满意同意（{agree_count}/{other_count}），房间成功锁定成队！",
            metadata={"appid": proposal_row["appid"], "proposal_id": proposal_row["id"]},
        )
    elif (other_count - disagree_count) * 2 <= other_count:
        conn.execute(
            "UPDATE room_lock_proposals SET status = 'rejected', resolved_at = ? WHERE id = ?",
            (now, proposal_row["id"]),
        )
        conn.execute("UPDATE team_rooms SET updated_at = ? WHERE id = ?", (now, room_id))
        append_room_message(
            conn,
            room_id,
            sender_id=None,
            msg_type="system",
            content=f"《{game_name}》未能获得过半其余队员同意（反对 {disagree_count}/{other_count}），可继续选游或发起新提案。",
            metadata={"appid": proposal_row["appid"], "proposal_id": proposal_row["id"]},
        )

    updated = conn.execute("SELECT * FROM room_lock_proposals WHERE id = ?", (proposal_row["id"],)).fetchone()
    return serialize_lock_proposal(conn, updated, members)


def append_room_message(
    conn: sqlite3.Connection,
    room_id: int,
    *,
    sender_id: Optional[int],
    msg_type: str,
    content: str,
    metadata: Optional[dict] = None,
) -> dict:
    now = utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO room_messages (room_id, sender_id, msg_type, content, metadata_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            room_id,
            sender_id,
            msg_type,
            content,
            json.dumps(metadata, ensure_ascii=False) if metadata is not None else None,
            now,
        ),
    )
    conn.execute("UPDATE team_rooms SET updated_at = ? WHERE id = ?", (now, room_id))
    row = conn.execute(
        """
        SELECT m.*, u.nickname AS sender_nickname, u.username AS sender_username
        FROM room_messages m
        LEFT JOIN users u ON u.id = m.sender_id
        WHERE m.id = ?
        """,
        (cur.lastrowid,),
    ).fetchone()
    return _row_to_room_message(row)


def _row_to_room_message(row: sqlite3.Row) -> dict:
    meta_raw = row["metadata_json"]
    try:
        metadata = json.loads(meta_raw) if meta_raw else None
    except ValueError:
        metadata = None
    return {
        "id": row["id"],
        "room_id": row["room_id"],
        "sender_id": row["sender_id"],
        "sender_nickname": row["sender_nickname"] if row["sender_id"] else ("AI 组队参谋" if row["msg_type"] == "ai_proposal" else "系统通知"),
        "sender_username": row["sender_username"],
        "msg_type": row["msg_type"],
        "content": row["content"],
        "metadata": metadata,
        "created_at": row["created_at"],
    }


def list_room_messages(
    conn: sqlite3.Connection, room_id: int, *, after_id: int = 0, limit: int = 100
) -> list[dict]:
    rows = conn.execute(
        """
        SELECT m.*, u.nickname AS sender_nickname, u.username AS sender_username
        FROM room_messages m
        LEFT JOIN users u ON u.id = m.sender_id
        WHERE m.room_id = ? AND m.id > ?
        ORDER BY m.id ASC
        LIMIT ?
        """,
        (room_id, after_id, limit),
    ).fetchall()
    return [_row_to_room_message(r) for r in rows]


def find_user_row_for_invite(
    conn: sqlite3.Connection, query_text: str, parsed_steam_id: Optional[str] = None
) -> Optional[sqlite3.Row]:
    """Find a target user by username, SteamID64, or exact nickname."""
    row = get_user_row_by_login_account(conn, query_text, parsed_steam_id)
    if row:
        return row
    return conn.execute(
        "SELECT * FROM users WHERE nickname = ? ORDER BY id ASC LIMIT 1",
        (query_text,),
    ).fetchone()


def _serialize_room_invite(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "room_id": row["room_id"],
        "room_title": row["room_title"],
        "room_status": row["room_status"],
        "room_max_members": row["room_max_members"],
        "room_member_count": row["room_member_count"],
        "inviter_id": row["inviter_id"],
        "inviter_nickname": row["inviter_nickname"],
        "inviter_username": row["inviter_username"],
        "invitee_id": row["invitee_id"],
        "invitee_nickname": row["invitee_nickname"],
        "status": row["status"],
        "message": row["message"],
        "created_at": row["created_at"],
        "responded_at": row["responded_at"],
    }


def get_room_invite(conn: sqlite3.Connection, invite_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM room_invites WHERE id = ?", (invite_id,)).fetchone()


def get_room_invite_view(conn: sqlite3.Connection, invite_id: int) -> Optional[dict]:
    row = conn.execute(
        """
        SELECT i.*,
               r.title AS room_title,
               r.status AS room_status,
               r.max_members AS room_max_members,
               (SELECT COUNT(*) FROM team_room_members m WHERE m.room_id = r.id) AS room_member_count,
               u_from.nickname AS inviter_nickname,
               u_from.username AS inviter_username,
               u_to.nickname AS invitee_nickname
        FROM room_invites i
        JOIN team_rooms r ON r.id = i.room_id
        JOIN users u_from ON u_from.id = i.inviter_id
        JOIN users u_to ON u_to.id = i.invitee_id
        WHERE i.id = ?
        """,
        (invite_id,),
    ).fetchone()
    return _serialize_room_invite(row) if row else None


def create_room_invite(
    conn: sqlite3.Connection,
    *,
    room_id: int,
    inviter_id: int,
    invitee_id: int,
    message: str = "",
    status: str = "pending",
) -> dict:
    now = utc_now_iso()
    clean_msg = message.strip()[:200]
    responded_at = now if status != "pending" else None

    if status == "pending":
        existing = conn.execute(
            "SELECT id FROM room_invites WHERE room_id = ? AND invitee_id = ? AND status = 'pending' ORDER BY id DESC LIMIT 1",
            (room_id, invitee_id),
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE room_invites SET inviter_id = ?, message = ?, created_at = ? WHERE id = ?",
                (inviter_id, clean_msg, now, existing["id"]),
            )
            return get_room_invite_view(conn, existing["id"])

    cur = conn.execute(
        """
        INSERT INTO room_invites (room_id, inviter_id, invitee_id, status, message, created_at, responded_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (room_id, inviter_id, invitee_id, status, clean_msg, now, responded_at),
    )
    return get_room_invite_view(conn, cur.lastrowid)


def list_user_invites(
    conn: sqlite3.Connection, user_id: int, *, status: Optional[str] = "pending", limit: int = 30
) -> list[dict]:
    sql = """
        SELECT i.*,
               r.title AS room_title,
               r.status AS room_status,
               r.max_members AS room_max_members,
               (SELECT COUNT(*) FROM team_room_members m WHERE m.room_id = r.id) AS room_member_count,
               u_from.nickname AS inviter_nickname,
               u_from.username AS inviter_username,
               u_to.nickname AS invitee_nickname
        FROM room_invites i
        JOIN team_rooms r ON r.id = i.room_id
        JOIN users u_from ON u_from.id = i.inviter_id
        JOIN users u_to ON u_to.id = i.invitee_id
        WHERE i.invitee_id = ?
    """
    params: list = [user_id]
    if status:
        sql += " AND i.status = ?"
        params.append(status)
    sql += " ORDER BY i.id DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(sql, tuple(params)).fetchall()
    return [_serialize_room_invite(r) for r in rows]


def update_room_invite_status(conn: sqlite3.Connection, invite_id: int, status: str) -> None:
    now = utc_now_iso()
    conn.execute(
        "UPDATE room_invites SET status = ?, responded_at = ? WHERE id = ?",
        (status, now, invite_id),
    )


def cancel_pending_room_invites(conn: sqlite3.Connection, room_id: int) -> None:
    now = utc_now_iso()
    conn.execute(
        "UPDATE room_invites SET status = 'cancelled', responded_at = ? WHERE room_id = ? AND status = 'pending'",
        (now, room_id),
    )


def _today_usage_date() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def get_llm_daily_usage(
    conn: sqlite3.Connection,
    user_id: Optional[int] = None,
    *,
    user_limit: int = 50,
    global_limit: int = 500,
) -> dict:
    usage_date = _today_usage_date()
    g_row = conn.execute(
        "SELECT calls_count FROM llm_usage_daily WHERE usage_date = ? AND scope = 'global'",
        (usage_date,),
    ).fetchone()
    global_used = int(g_row["calls_count"]) if g_row else 0
    user_used = 0
    if user_id is not None:
        u_row = conn.execute(
            "SELECT calls_count FROM llm_usage_daily WHERE usage_date = ? AND scope = ?",
            (usage_date, f"user:{user_id}"),
        ).fetchone()
        user_used = int(u_row["calls_count"]) if u_row else 0
    return {
        "usage_date": usage_date,
        "global_used": global_used,
        "global_limit": global_limit,
        "user_used": user_used,
        "user_limit": user_limit,
    }


def consume_llm_daily_quota(
    conn: sqlite3.Connection,
    user_id: Optional[int],
    *,
    user_limit: int = 50,
    global_limit: int = 500,
) -> tuple[bool, Optional[str]]:
    """Atomically check global and per-user daily LLM caps and increment if allowed."""
    usage_date = _today_usage_date()
    now = utc_now_iso()
    usage = get_llm_daily_usage(conn, user_id, user_limit=user_limit, global_limit=global_limit)
    if global_limit > 0 and usage["global_used"] >= global_limit:
        return (
            False,
            f"全站今日外部大模型调用额度已达上限（{global_limit} 次/天），已自动切换为本地 RAG 兜底模式。",
        )
    if user_id is not None and user_limit > 0 and usage["user_used"] >= user_limit:
        return (
            False,
            f"你今日的外部大模型调用已达配额上限（{user_limit} 次/天），已自动切换为本地 RAG 兜底模式。",
        )

    scopes = ["global"] + ([f"user:{user_id}"] if user_id is not None else [])
    for scope in scopes:
        conn.execute(
            """
            INSERT INTO llm_usage_daily (usage_date, scope, calls_count, updated_at)
            VALUES (?, ?, 1, ?)
            ON CONFLICT(usage_date, scope) DO UPDATE SET
                calls_count = llm_usage_daily.calls_count + 1,
                updated_at = excluded.updated_at
            """,
            (usage_date, scope, now),
        )
    return True, None


def create_user_notification(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    kind: str,
    title: str,
    body: str,
    related_type: Optional[str] = None,
    related_id: Optional[int] = None,
) -> int:
    """Persist an official notification for a user."""
    cur = conn.execute(
        """
        INSERT INTO user_notifications (user_id, kind, title, body, related_type, related_id, is_read, created_at)
        VALUES (?, ?, ?, ?, ?, ?, 0, ?)
        """,
        (int(user_id), kind, title.strip(), body.strip(), related_type, related_id, utc_now_iso()),
    )
    return int(cur.lastrowid)
