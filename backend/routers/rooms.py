"""Public team lobby, instant join, live voting, majority lock confirmation, invites, realtime push, and in-room AI advisor."""
import asyncio
import importlib.util
import json
import threading
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ai.agent import advise_team_room, resolve_llm_execution_mode, select_room_candidates_for_prompt
from ai.config import get_llm_config
from db import get_conn
from models import (
    add_room_candidate,
    append_room_message,
    cancel_pending_room_invites,
    create_room_invite,
    create_team_room,
    evaluate_lock_proposal,
    find_user_row_for_invite,
    get_active_lock_proposal,
    get_latest_lock_proposal,
    get_room_invite,
    get_room_invite_view,
    get_room_members_detailed,
    get_room_row,
    get_user_by_id,
    get_user_row_by_id,
    join_team_room_instant,
    list_room_candidates_with_votes,
    list_room_messages,
    list_team_rooms,
    list_user_game_states,
    list_user_invites,
    serialize_lock_proposal,
    set_room_vote,
    steam_profile_url,
    update_room_invite_status,
    update_room_meetup,
    utc_now_iso,
)
from rag.retriever import RagIndexUnavailable, RagRetriever
from rate_limit import require_rate_limit
from security import decode_access_token, get_current_user, get_optional_user, parse_steam_account_input

router = APIRouter(tags=["rooms"])

WS_SUPPORTED = bool(importlib.util.find_spec("websockets") or importlib.util.find_spec("wsproto"))


class RoomHub:
    """Thread-safe in-memory broadcaster pushing room update events to SSE & WebSocket clients."""

    def __init__(self) -> None:
        self._sse_subs: dict[int, set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]]] = {}
        self._ws_subs: dict[int, set[tuple[asyncio.AbstractEventLoop, WebSocket]]] = {}
        self._lock = threading.Lock()

    def subscribe_sse(self, room_id: int) -> tuple[asyncio.AbstractEventLoop, asyncio.Queue]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue(maxsize=64)
        sub = (loop, queue)
        with self._lock:
            self._sse_subs.setdefault(room_id, set()).add(sub)
        return sub

    def unsubscribe_sse(self, room_id: int, sub: tuple[asyncio.AbstractEventLoop, asyncio.Queue]) -> None:
        with self._lock:
            subs = self._sse_subs.get(room_id)
            if subs:
                subs.discard(sub)
                if not subs:
                    self._sse_subs.pop(room_id, None)

    def subscribe_ws(self, room_id: int, ws: WebSocket) -> tuple[asyncio.AbstractEventLoop, WebSocket]:
        sub = (asyncio.get_running_loop(), ws)
        with self._lock:
            self._ws_subs.setdefault(room_id, set()).add(sub)
        return sub

    def unsubscribe_ws(self, room_id: int, sub: tuple[asyncio.AbstractEventLoop, WebSocket]) -> None:
        with self._lock:
            subs = self._ws_subs.get(room_id)
            if subs:
                subs.discard(sub)
                if not subs:
                    self._ws_subs.pop(room_id, None)

    @staticmethod
    def _enqueue(queue: asyncio.Queue, payload: dict) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(payload)
        except asyncio.QueueFull:
            pass

    async def _safe_ws_send(
        self, room_id: int, sub: tuple[asyncio.AbstractEventLoop, WebSocket], payload: dict
    ) -> None:
        try:
            await sub[1].send_json(payload)
        except Exception:
            self.unsubscribe_ws(room_id, sub)

    def notify_room(self, room_id: int, event: str, *, extra: Optional[dict] = None) -> None:
        payload = {"type": "room_updated", "room_id": room_id, "event": event, "at": utc_now_iso()}
        if extra:
            payload.update(extra)
        with self._lock:
            sse_targets = list(self._sse_subs.get(room_id, ()))
            ws_targets = list(self._ws_subs.get(room_id, ()))
        for loop, queue in sse_targets:
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(self._enqueue, queue, payload)
            except RuntimeError:
                pass
        for sub in ws_targets:
            loop = sub[0]
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(asyncio.create_task, self._safe_ws_send(room_id, sub, payload))
            except RuntimeError:
                pass


room_hub = RoomHub()


class CreateRoomRequest(BaseModel):
    title: str = Field(min_length=2, max_length=60)
    max_members: int = Field(default=4, ge=2, le=4)
    budget_usd: Optional[float] = Field(default=None, ge=0, le=1000)
    schedule_slot: Literal["morning", "afternoon", "evening", "late_night", "weekend", "flexible"] = "evening"
    target_tags: list[str] = Field(default_factory=list, max_length=8)
    description: str = Field(default="", max_length=300)
    candidate_appids: list[str] = Field(default_factory=list, max_length=5)


class RoomRecommendRequest(BaseModel):
    strategy: Literal["average", "least_misery"] = "average"
    ownership: Literal["any", "partial", "all_owned", "none"] = "any"
    max_price_usd: Optional[float] = Field(default=None, ge=0, le=1000)
    topk: int = Field(default=10, ge=1, le=30)


class AddCandidateRequest(BaseModel):
    appid: str = Field(min_length=1, max_length=20)
    reason: str = Field(default="", max_length=200)


class VoteRequest(BaseModel):
    appid: str = Field(min_length=1, max_length=20)
    score: Literal[-1, 0, 1]


class LockProposalRequest(BaseModel):
    appid: str = Field(min_length=1, max_length=20)


class LockRespondRequest(BaseModel):
    agree: bool


class RoomMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=1000)


class RoomAiAdviseRequest(BaseModel):
    prompt: str = Field(default="", max_length=1000)
    strategy: Literal["average", "least_misery"] = "average"
    max_price_usd: Optional[float] = Field(default=None, ge=0, le=1000)
    auto_add_candidates: bool = True
    mode: Literal["auto", "local"] = "auto"


class RoomMeetupRequest(BaseModel):
    connect_mode: Literal["steam_invite", "lobby_code", "dedicated_server", "lan_or_p2p"] = "steam_invite"
    connect_detail: str = Field(default="", max_length=160)
    voice_channel: str = Field(default="", max_length=80)
    scheduled_time: str = Field(default="", max_length=80)
    note: str = Field(default="", max_length=240)


class KickMemberRequest(BaseModel):
    user_id: int = Field(ge=1)


class RoomInviteRequest(BaseModel):
    invitee_id: Optional[int] = Field(default=None, ge=1)
    account: str = Field(default="", max_length=120)
    message: str = Field(default="", max_length=200)


class InviteRespondRequest(BaseModel):
    accept: bool


def _svc():
    from service import get_service

    return get_service()


def _public_member_view(m: dict) -> dict:
    return {
        "user_id": m["user_id"],
        "username": m["username"],
        "nickname": m["nickname"],
        "steam_id": m.get("steam_id"),
        "steam_profile_url": steam_profile_url(m.get("steam_id")),
        "active_slot": m["active_slot"],
        "bio": m["bio"],
        "is_demo": m["is_demo"],
        "role": m["role"],
        "joined_at": m["joined_at"],
        "liked_tags": m["liked_tags"],
        "budget_usd": m["budget_usd"],
        "avoid_aspects": m["avoid_aspects"],
        "owned_count": m["owned_count"],
        "has_library": m["owned_count"] > 0,
        "has_preferences": bool(m["liked_tags"]),
    }


def _enrich_candidates(candidates: list[dict], members: list[dict], svc) -> list[dict]:
    enriched = []
    for c in candidates:
        aid = c["appid"]
        game = svc.games.get(aid, {})
        member_ownership = [
            {
                "user_id": m["user_id"],
                "nickname": m["nickname"],
                "owned": aid in m["owned_map"],
            }
            for m in members
        ]
        enriched.append(
            {
                **c,
                "name": game.get("name", aid),
                "name_zh": game.get("name_zh"),
                "price_usd": game.get("price_usd"),
                "is_free": bool(game.get("is_free")),
                "coop": bool(game.get("coop")),
                "multiplayer": bool(game.get("multiplayer")),
                "positive_rate": game.get("positive_rate"),
                "tags": game.get("tags_list", [])[:6],
                "owner_count": sum(1 for x in member_ownership if x["owned"]),
                "member_ownership": member_ownership,
            }
        )
    return enriched


def _build_room_snapshot(conn, room_id: int, *, after_message_id: int = 0) -> dict:
    room_row = get_room_row(conn, room_id)
    if not room_row:
        raise HTTPException(status_code=404, detail="组队房间不存在")
    svc = _svc()
    members = get_room_members_detailed(conn, room_id)
    candidates_raw = list_room_candidates_with_votes(conn, room_id)
    candidates = _enrich_candidates(candidates_raw, members, svc)

    active_prop = get_active_lock_proposal(conn, room_id)
    if active_prop:
        g = svc.games.get(active_prop["appid"], {})
        lock_proposal = evaluate_lock_proposal(conn, active_prop, members, g.get("name", active_prop["appid"]))
        room_row = get_room_row(conn, room_id)
    else:
        latest_prop = get_latest_lock_proposal(conn, room_id)
        lock_proposal = serialize_lock_proposal(conn, latest_prop, members)
    if lock_proposal:
        g = svc.games.get(lock_proposal["appid"], {})
        lock_proposal["game_name"] = g.get("name", lock_proposal["appid"])

    messages = list_room_messages(conn, room_id, after_id=after_message_id)
    owner_user = next((m for m in members if m["role"] == "owner"), None)
    locked_game = None
    if room_row["locked_appid"]:
        lg = svc.games.get(room_row["locked_appid"], {})
        locked_game = {
            "appid": room_row["locked_appid"],
            "name": lg.get("name", room_row["locked_appid"]),
            "price_usd": lg.get("price_usd"),
            "coop": bool(lg.get("coop")),
            "multiplayer": bool(lg.get("multiplayer")),
        }

    from models import _row_to_room

    room_dict = _row_to_room(room_row)
    room_dict["member_count"] = len(members)
    room_dict["owner_nickname"] = owner_user["nickname"] if owner_user else None
    room_dict["locked_game"] = locked_game

    return {
        "room": room_dict,
        "members": [_public_member_view(m) for m in members],
        "candidates": candidates,
        "lock_proposal": lock_proposal,
        "messages": messages,
        "realtime": {"websocket": WS_SUPPORTED, "sse": True},
    }


def _require_member(conn, room_id: int, user_id: int) -> tuple[dict, list[dict]]:
    room_row = get_room_row(conn, room_id)
    if not room_row:
        raise HTTPException(status_code=404, detail="组队房间不存在")
    members = get_room_members_detailed(conn, room_id)
    if user_id not in {m["user_id"] for m in members}:
        raise HTTPException(status_code=403, detail="请先加入该房间后再执行此操作")
    return dict(room_row), members


def _require_owner(conn, room_id: int, user_id: int) -> tuple[dict, list[dict]]:
    room_row, members = _require_member(conn, room_id, user_id)
    if room_row["owner_id"] != user_id:
        raise HTTPException(status_code=403, detail="仅房主可执行此操作")
    return room_row, members


def _remove_member_and_reconcile(
    conn,
    room_id: int,
    target: dict,
    members: list[dict],
    svc,
    *,
    reason_prefix: str,
) -> Optional[list[dict]]:
    """Remove a member (leave or kick), clean votes/lock responses, transfer ownership or close, and return remaining members."""
    now = utc_now_iso()
    conn.execute(
        "DELETE FROM team_room_members WHERE room_id = ? AND user_id = ?",
        (room_id, target["user_id"]),
    )
    conn.execute(
        "DELETE FROM room_votes WHERE room_id = ? AND user_id = ?",
        (room_id, target["user_id"]),
    )

    active_prop = get_active_lock_proposal(conn, room_id)
    if active_prop:
        conn.execute(
            "DELETE FROM room_lock_responses WHERE proposal_id = ? AND user_id = ?",
            (active_prop["id"], target["user_id"]),
        )

    remaining = [m for m in members if m["user_id"] != target["user_id"]]
    if not remaining:
        if active_prop:
            conn.execute(
                "UPDATE room_lock_proposals SET status = 'cancelled', resolved_at = ? WHERE id = ?",
                (now, active_prop["id"]),
            )
        cancel_pending_room_invites(conn, room_id)
        conn.execute(
            "UPDATE team_rooms SET status = 'closed', updated_at = ? WHERE id = ?",
            (now, room_id),
        )
        append_room_message(
            conn,
            room_id,
            sender_id=None,
            msg_type="system",
            content=f"{reason_prefix}，房间无剩余成员已关闭",
        )
        return None

    if target["role"] == "owner":
        next_owner = remaining[0]
        conn.execute(
            "UPDATE team_room_members SET role = 'owner' WHERE room_id = ? AND user_id = ?",
            (room_id, next_owner["user_id"]),
        )
        conn.execute(
            "UPDATE team_rooms SET owner_id = ?, updated_at = ? WHERE id = ?",
            (next_owner["user_id"], now, room_id),
        )
        append_room_message(
            conn,
            room_id,
            sender_id=None,
            msg_type="system",
            content=f"{reason_prefix}，房主已自动移交给 {next_owner['nickname']}",
        )
    else:
        conn.execute("UPDATE team_rooms SET updated_at = ? WHERE id = ?", (now, room_id))
        append_room_message(
            conn,
            room_id,
            sender_id=None,
            msg_type="system",
            content=reason_prefix,
        )

    if active_prop:
        g = svc.games.get(active_prop["appid"], {})
        game_name = g.get("name", active_prop["appid"])
        if active_prop["proposer_id"] == target["user_id"] or len(remaining) < 2:
            conn.execute(
                "UPDATE room_lock_proposals SET status = 'cancelled', resolved_at = ? WHERE id = ?",
                (now, active_prop["id"]),
            )
            append_room_message(
                conn,
                room_id,
                sender_id=None,
                msg_type="system",
                content=f"由于成员变动，《{game_name}》的锁定确认已取消",
            )
        else:
            evaluate_lock_proposal(conn, active_prop, remaining, game_name)
    return remaining


@router.get("/api/rooms")
def list_rooms(
    status: Optional[str] = Query(default=None, pattern="^(recruiting|voting|locked|closed)$"),
    schedule_slot: Optional[str] = Query(
        default=None, pattern="^(morning|afternoon|evening|late_night|weekend|flexible)$"
    ),
    tag: Optional[str] = Query(default=None, max_length=50),
    max_budget: Optional[float] = Query(default=None, ge=0, le=1000),
    has_space: bool = False,
    mine: bool = False,
    current_user: Optional[dict] = Depends(get_optional_user),
):
    if mine and not current_user:
        raise HTTPException(status_code=401, detail="查看我的房间请先登录")
    svc = _svc()
    with get_conn() as conn:
        items = list_team_rooms(
            conn,
            status=status,
            schedule_slot=schedule_slot,
            tag=tag,
            max_budget=max_budget,
            has_space=has_space,
            member_user_id=current_user["id"] if mine else None,
        )
    for item in items:
        if item.get("locked_appid"):
            g = svc.games.get(item["locked_appid"], {})
            item["locked_game_name"] = g.get("name", item["locked_appid"])
    return {"ok": True, "data": {"total": len(items), "items": items}}


@router.post("/api/rooms", dependencies=[Depends(require_rate_limit("room_write"))])
def create_room(body: CreateRoomRequest, current_user: dict = Depends(get_current_user)):
    svc = _svc()
    with get_conn() as conn:
        room = create_team_room(
            conn,
            owner_id=current_user["id"],
            title=body.title,
            max_members=body.max_members,
            budget_usd=body.budget_usd,
            schedule_slot=body.schedule_slot,
            target_tags=body.target_tags,
            description=body.description,
        )
        for aid in body.candidate_appids:
            aid = str(aid).strip()
            if aid in svc.games:
                add_room_candidate(
                    conn,
                    room["id"],
                    aid,
                    added_by=current_user["id"],
                    source="room_draft",
                    reason="建房初始候选",
                )
        snapshot = _build_room_snapshot(conn, room["id"])
    return {"ok": True, "data": snapshot}


@router.get("/api/rooms/{room_id}")
def get_room_detail(room_id: int, after_message_id: int = Query(default=0, ge=0)):
    with get_conn() as conn:
        snapshot = _build_room_snapshot(conn, room_id, after_message_id=after_message_id)
    return {"ok": True, "data": snapshot}


@router.post("/api/rooms/{room_id}/join")
def join_room(room_id: int, current_user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        room_row = get_room_row(conn, room_id)
        if not room_row:
            raise HTTPException(status_code=404, detail="组队房间不存在")
        members = get_room_members_detailed(conn, room_id)
        if any(m["user_id"] == current_user["id"] for m in members):
            return {"ok": True, "data": {"status": "already_member", **_build_room_snapshot(conn, room_id)}}
        if room_row["status"] in ("locked", "closed"):
            raise HTTPException(status_code=400, detail="该房间已锁定成队或已关闭，无法加入")
        if len(members) >= room_row["max_members"]:
            raise HTTPException(status_code=400, detail="该房间人数已满")
        join_state = join_team_room_instant(conn, room_id, current_user["id"])
        snapshot = _build_room_snapshot(conn, room_id)
    room_hub.notify_room(room_id, "member_joined")
    return {"ok": True, "data": {"status": join_state, **snapshot}}


@router.post("/api/rooms/{room_id}/leave")
def leave_room(room_id: int, current_user: dict = Depends(get_current_user)):
    svc = _svc()
    with get_conn() as conn:
        _, members = _require_member(conn, room_id, current_user["id"])
        leaving = next(m for m in members if m["user_id"] == current_user["id"])
        remaining = _remove_member_and_reconcile(
            conn,
            room_id,
            leaving,
            members,
            svc,
            reason_prefix=f"{leaving['nickname']} 离开了房间",
        )
        if remaining is None:
            room_hub.notify_room(room_id, "room_closed")
            return {"ok": True, "data": {"room_id": room_id, "room_closed": True}}
        snapshot = _build_room_snapshot(conn, room_id)
    room_hub.notify_room(room_id, "member_left")
    return {"ok": True, "data": {"room_closed": False, **snapshot}}


@router.post("/api/rooms/{room_id}/kick")
def kick_member(
    room_id: int,
    body: KickMemberRequest,
    current_user: dict = Depends(get_current_user),
):
    svc = _svc()
    if body.user_id == current_user["id"]:
        raise HTTPException(status_code=400, detail="不能移出自己，如需退出请使用退出房间")
    with get_conn() as conn:
        room_row, members = _require_owner(conn, room_id, current_user["id"])
        if room_row["status"] == "closed":
            raise HTTPException(status_code=400, detail="房间已关闭")
        target = next((m for m in members if m["user_id"] == body.user_id), None)
        if not target:
            raise HTTPException(status_code=404, detail="该玩家不在房间中")
        _remove_member_and_reconcile(
            conn,
            room_id,
            target,
            members,
            svc,
            reason_prefix=f"{target['nickname']} 已被房主移出房间",
        )
        snapshot = _build_room_snapshot(conn, room_id)
    room_hub.notify_room(room_id, "member_kicked", extra={"kicked_user_id": body.user_id})
    return {"ok": True, "data": snapshot}


@router.post("/api/rooms/{room_id}/close")
def close_room(room_id: int, current_user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        room_row, _ = _require_owner(conn, room_id, current_user["id"])
        if room_row["status"] != "closed":
            now = utc_now_iso()
            active_prop = get_active_lock_proposal(conn, room_id)
            if active_prop:
                conn.execute(
                    "UPDATE room_lock_proposals SET status = 'cancelled', resolved_at = ? WHERE id = ?",
                    (now, active_prop["id"]),
                )
            cancel_pending_room_invites(conn, room_id)
            conn.execute(
                "UPDATE team_rooms SET status = 'closed', updated_at = ? WHERE id = ?",
                (now, room_id),
            )
            append_room_message(
                conn,
                room_id,
                sender_id=None,
                msg_type="system",
                content=f"房主 {current_user['nickname']} 关闭了房间",
            )
        snapshot = _build_room_snapshot(conn, room_id)
    room_hub.notify_room(room_id, "room_closed")
    return {"ok": True, "data": snapshot}


@router.post("/api/rooms/{room_id}/unlock")
def unlock_room(room_id: int, current_user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        room_row, _ = _require_owner(conn, room_id, current_user["id"])
        if room_row["status"] == "closed":
            raise HTTPException(status_code=400, detail="已关闭的房间无法解锁")
        if room_row["status"] != "locked":
            raise HTTPException(status_code=400, detail="当前房间未处于锁定状态")
        cand_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM room_candidates WHERE room_id = ?",
            (room_id,),
        ).fetchone()
        next_status = "voting" if cand_row and cand_row["cnt"] > 0 else "recruiting"
        now = utc_now_iso()
        conn.execute(
            "UPDATE team_rooms SET status = ?, locked_appid = NULL, updated_at = ? WHERE id = ?",
            (next_status, now, room_id),
        )
        append_room_message(
            conn,
            room_id,
            sender_id=None,
            msg_type="system",
            content=f"房主 {current_user['nickname']} 已解锁房间，大家可继续投票并重新选定游戏",
        )
        snapshot = _build_room_snapshot(conn, room_id)
    room_hub.notify_room(room_id, "room_unlocked")
    return {"ok": True, "data": snapshot}


@router.get("/api/rooms/{room_id}/candidate-mates")
def room_candidate_mates(
    room_id: int,
    topk: int = Query(default=8, ge=1, le=20),
    current_user: Optional[dict] = Depends(get_optional_user),
):
    svc = _svc()
    with get_conn() as conn:
        room_row = get_room_row(conn, room_id)
        if not room_row:
            raise HTTPException(status_code=404, detail="组队房间不存在")
        members = get_room_members_detailed(conn, room_id)
        member_ids = {m["user_id"] for m in members}

        other_rows = conn.execute(
            """
            SELECT u.id AS user_id, u.username, u.nickname, u.active_slot, u.is_demo,
                   p.liked_tags_json
            FROM users u
            LEFT JOIN user_preferences p ON p.user_id = u.id
            ORDER BY u.id ASC
            """
        ).fetchall()

        from models import _safe_json_list, _row_to_room

        candidates = []
        for row in other_rows:
            if row["user_id"] in member_ids:
                continue
            states = list_user_game_states(conn, row["user_id"], status="owned")
            candidates.append(
                {
                    "user_id": row["user_id"],
                    "username": row["username"],
                    "nickname": row["nickname"],
                    "active_slot": row["active_slot"],
                    "is_demo": bool(row["is_demo"]),
                    "liked_tags": _safe_json_list(row["liked_tags_json"]),
                    "owned_map": {s["appid"]: s["playtime_minutes"] for s in states},
                }
            )
        room_dict = _row_to_room(room_row)

    matched = svc.match_candidates_for_room(
        members,
        candidates,
        schedule_slot=room_dict["schedule_slot"],
        target_tags=room_dict["target_tags"],
        topk=topk,
    )
    return {"ok": True, "data": {"room_id": room_id, "items": matched}}


@router.post("/api/rooms/{room_id}/recommend")
def recommend_for_room(
    room_id: int,
    body: Optional[RoomRecommendRequest] = None,
    current_user: dict = Depends(get_current_user),
):
    req = body or RoomRecommendRequest()
    svc = _svc()
    retriever = RagRetriever()

    with get_conn() as conn:
        room_row, members = _require_member(conn, room_id, current_user["id"])
        from models import _row_to_room

        room_dict = _row_to_room(room_row)

    effective_budget = req.max_price_usd if req.max_price_usd is not None else room_dict["budget_usd"]
    result = svc.recommend_for_room_members(
        members,
        strategy=req.strategy,
        topk=req.topk,
        ownership=req.ownership,
        max_price_usd=effective_budget,
        target_tags=room_dict["target_tags"],
    )

    for item in result["items"]:
        try:
            digest = retriever.get_game_digest(item["appid"])
        except RagIndexUnavailable:
            digest = None
        item["has_deep_review"] = bool(digest and digest.get("has_deep_review"))
        item["absa_summary"] = (
            [
                {
                    "aspect": ax["aspect"],
                    "name": ax["name"],
                    "positive_share": ax.get("positive_share"),
                    "sample_total": ax.get("sample_total", 0),
                }
                for ax in (digest.get("absa_summary") or [])
                if ax.get("sample_total", 0) > 0
            ]
            if item["has_deep_review"]
            else []
        )
    return {"ok": True, "data": result}


@router.post("/api/rooms/{room_id}/candidates")
def add_candidate(
    room_id: int,
    body: AddCandidateRequest,
    current_user: dict = Depends(get_current_user),
):
    svc = _svc()
    appid = body.appid.strip()
    if appid not in svc.games:
        raise HTTPException(status_code=404, detail=f"游戏 {appid} 不在目录中")
    with get_conn() as conn:
        room_row, _ = _require_member(conn, room_id, current_user["id"])
        if room_row["status"] in ("locked", "closed"):
            raise HTTPException(status_code=400, detail="房间已锁定或关闭，不能再添加候选游戏")
        added = add_room_candidate(
            conn,
            room_id,
            appid,
            added_by=current_user["id"],
            source="manual",
            reason=body.reason or "成员提名候选",
        )
        if added:
            append_room_message(
                conn,
                room_id,
                sender_id=None,
                msg_type="system",
                content=f"{current_user['nickname']} 将《{svc.games[appid]['name']}》加入了候选投票池",
            )
        snapshot = _build_room_snapshot(conn, room_id)
    room_hub.notify_room(room_id, "candidate_added")
    return {"ok": True, "data": {"added": added, **snapshot}}


@router.post("/api/rooms/{room_id}/vote")
def vote_candidate(
    room_id: int,
    body: VoteRequest,
    current_user: dict = Depends(get_current_user),
):
    svc = _svc()
    appid = body.appid.strip()
    if appid not in svc.games:
        raise HTTPException(status_code=404, detail=f"游戏 {appid} 不在目录中")
    with get_conn() as conn:
        room_row, _ = _require_member(conn, room_id, current_user["id"])
        if room_row["status"] in ("locked", "closed"):
            raise HTTPException(status_code=400, detail="房间已锁定或关闭，无法继续投票")
        add_room_candidate(
            conn,
            room_id,
            appid,
            added_by=current_user["id"],
            source="vote",
            reason="成员投票加入",
        )
        set_room_vote(conn, room_id, appid, current_user["id"], body.score)
        snapshot = _build_room_snapshot(conn, room_id)
    room_hub.notify_room(room_id, "vote_updated")
    return {"ok": True, "data": snapshot}


@router.post("/api/rooms/{room_id}/lock-proposal")
def create_lock_proposal(
    room_id: int,
    body: LockProposalRequest,
    current_user: dict = Depends(get_current_user),
):
    svc = _svc()
    appid = body.appid.strip()
    if appid not in svc.games:
        raise HTTPException(status_code=404, detail=f"游戏 {appid} 不在目录中")

    with get_conn() as conn:
        room_row, members = _require_member(conn, room_id, current_user["id"])
        if room_row["status"] in ("locked", "closed"):
            raise HTTPException(status_code=400, detail="房间已锁定或已关闭")
        if len(members) < 2:
            raise HTTPException(status_code=400, detail="至少需要 2 名成员才能发起选定成队投票")
        if get_active_lock_proposal(conn, room_id):
            raise HTTPException(status_code=409, detail="当前已有进行中的锁定确认，请先投票或由发起人取消")

        add_room_candidate(
            conn,
            room_id,
            appid,
            added_by=current_user["id"],
            source="lock_proposal",
            reason="成员选定待确认",
        )
        now = utc_now_iso()
        cur = conn.execute(
            "INSERT INTO room_lock_proposals (room_id, appid, proposer_id, status, created_at) VALUES (?, ?, ?, 'pending', ?)",
            (room_id, appid, current_user["id"], now),
        )
        conn.execute(
            "UPDATE team_rooms SET status = 'voting', updated_at = ? WHERE id = ?",
            (now, room_id),
        )
        game_name = svc.games[appid]["name"]
        others = [m for m in members if m["user_id"] != current_user["id"]]
        real_others = [m for m in others if not m.get("is_demo")]
        voting_pool = real_others if real_others else others
        other_count = len(voting_pool)
        needed = (other_count // 2) + 1
        append_room_message(
            conn,
            room_id,
            sender_id=None,
            msg_type="system",
            content=f"{current_user['nickname']} 选定了《{game_name}》作为最终游戏，等待其余 {other_count} 名队员投票（需至少 {needed} 人满意即可锁定成队，房间内演示人机将自动同意）",
            metadata={"appid": appid},
        )
        new_prop = conn.execute("SELECT * FROM room_lock_proposals WHERE id = ?", (cur.lastrowid,)).fetchone()
        evaluate_lock_proposal(conn, new_prop, members, game_name)
        snapshot = _build_room_snapshot(conn, room_id)
    room_hub.notify_room(room_id, "lock_proposed")
    return {"ok": True, "data": snapshot}


@router.post("/api/rooms/{room_id}/lock-proposal/respond")
def respond_lock_proposal(
    room_id: int,
    body: LockRespondRequest,
    current_user: dict = Depends(get_current_user),
):
    svc = _svc()
    with get_conn() as conn:
        room_row, members = _require_member(conn, room_id, current_user["id"])
        if room_row["status"] in ("locked", "closed"):
            raise HTTPException(status_code=400, detail="房间已锁定或已关闭")
        active_prop = get_active_lock_proposal(conn, room_id)
        if not active_prop:
            raise HTTPException(status_code=404, detail="当前没有待确认的锁定提案")
        if active_prop["proposer_id"] == current_user["id"]:
            raise HTTPException(status_code=400, detail="你发起了该锁定提案，请等待其余队员投票决定是否满意")

        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO room_lock_responses (proposal_id, user_id, agree, responded_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(proposal_id, user_id) DO UPDATE SET
                agree = excluded.agree,
                responded_at = excluded.responded_at
            """,
            (active_prop["id"], current_user["id"], 1 if body.agree else 0, now),
        )
        game_name = svc.games.get(active_prop["appid"], {}).get("name", active_prop["appid"])
        evaluate_lock_proposal(conn, active_prop, members, game_name)
        snapshot = _build_room_snapshot(conn, room_id)
    room_hub.notify_room(room_id, "lock_responded")
    return {"ok": True, "data": snapshot}


@router.delete("/api/rooms/{room_id}/lock-proposal")
def cancel_lock_proposal(room_id: int, current_user: dict = Depends(get_current_user)):
    svc = _svc()
    with get_conn() as conn:
        room_row, _ = _require_member(conn, room_id, current_user["id"])
        active_prop = get_active_lock_proposal(conn, room_id)
        if not active_prop:
            raise HTTPException(status_code=404, detail="当前没有待取消的锁定提案")
        if active_prop["proposer_id"] != current_user["id"] and room_row["owner_id"] != current_user["id"]:
            raise HTTPException(status_code=403, detail="仅提案发起人或房主可取消本次锁定")
        now = utc_now_iso()
        conn.execute(
            "UPDATE room_lock_proposals SET status = 'cancelled', resolved_at = ? WHERE id = ?",
            (now, active_prop["id"]),
        )
        game_name = svc.games.get(active_prop["appid"], {}).get("name", active_prop["appid"])
        append_room_message(
            conn,
            room_id,
            sender_id=None,
            msg_type="system",
            content=f"{current_user['nickname']} 取消了《{game_name}》的锁定确认",
        )
        snapshot = _build_room_snapshot(conn, room_id)
    room_hub.notify_room(room_id, "lock_cancelled")
    return {"ok": True, "data": snapshot}


@router.get("/api/rooms/{room_id}/messages")
def get_messages(
    room_id: int,
    after_id: int = Query(default=0, ge=0),
):
    with get_conn() as conn:
        if not get_room_row(conn, room_id):
            raise HTTPException(status_code=404, detail="组队房间不存在")
        msgs = list_room_messages(conn, room_id, after_id=after_id)
    return {"ok": True, "data": msgs}


@router.post("/api/rooms/{room_id}/messages", dependencies=[Depends(require_rate_limit("room_write"))])
def post_message(
    room_id: int,
    body: RoomMessageRequest,
    current_user: dict = Depends(get_current_user),
):
    text = body.content.strip()
    if not text:
        raise HTTPException(status_code=400, detail="消息内容不能为空")
    with get_conn() as conn:
        room_row, _ = _require_member(conn, room_id, current_user["id"])
        if room_row["status"] == "closed":
            raise HTTPException(status_code=400, detail="房间已关闭，无法继续发送消息")
        msg = append_room_message(
            conn,
            room_id,
            sender_id=current_user["id"],
            msg_type="text",
            content=text,
        )
    room_hub.notify_room(room_id, "message_posted", extra={"message_id": msg["id"]})
    return {"ok": True, "data": msg}


@router.post("/api/rooms/{room_id}/ai-advise", dependencies=[Depends(require_rate_limit("ai_chat"))])
def room_ai_advise(
    room_id: int,
    body: Optional[RoomAiAdviseRequest] = None,
    current_user: dict = Depends(get_current_user),
):
    req = body or RoomAiAdviseRequest()
    svc = _svc()
    cfg = get_llm_config()
    with get_conn() as conn:
        room_row, members = _require_member(conn, room_id, current_user["id"])
        from models import _row_to_room

        room_dict = _row_to_room(room_row)
        effective_mode, fallback_reason = resolve_llm_execution_mode(
            conn, cfg, req.mode, current_user["id"]
        )

    candidates, applied = select_room_candidates_for_prompt(
        svc,
        room_dict,
        members,
        strategy=req.strategy,
        explicit_max_price=req.max_price_usd,
        prompt=req.prompt,
        limit=8,
    )

    advice = advise_team_room(
        room=room_dict,
        members=members,
        candidates=candidates,
        prompt=req.prompt,
        mode=effective_mode,
        fallback_reason=fallback_reason,
    )

    with get_conn() as conn:
        if req.auto_add_candidates and room_row["status"] not in ("locked", "closed"):
            for p in advice["proposals"]:
                add_room_candidate(
                    conn,
                    room_id,
                    p["appid"],
                    added_by=current_user["id"],
                    source="ai_proposal",
                    reason=p["reason"],
                )
        msg = append_room_message(
            conn,
            room_id,
            sender_id=None,
            msg_type="ai_proposal",
            content=advice["summary"],
            metadata={
                "asked_by": current_user["nickname"],
                "prompt": req.prompt.strip(),
                "mode": advice["mode"],
                "model": advice["model"],
                "proposals": advice["proposals"],
                "cited_reviews": advice["cited_reviews"],
            },
        )
        snapshot = _build_room_snapshot(conn, room_id)

    room_hub.notify_room(room_id, "ai_advised", extra={"message_id": msg["id"]})
    return {
        "ok": True,
        "data": {
            "message": msg,
            "advice": advice,
            "snapshot": snapshot,
        },
    }


@router.put("/api/rooms/{room_id}/meetup")
def update_meetup_plan(
    room_id: int,
    body: RoomMeetupRequest,
    current_user: dict = Depends(get_current_user),
):
    mode_labels = {
        "steam_invite": "Steam 好友直邀",
        "lobby_code": "游戏内房间号/密码",
        "dedicated_server": "服务器 IP 直连",
        "lan_or_p2p": "联机加速/组网工具",
    }
    meetup = {
        "connect_mode": body.connect_mode,
        "connect_label": mode_labels[body.connect_mode],
        "connect_detail": body.connect_detail.strip(),
        "voice_channel": body.voice_channel.strip(),
        "scheduled_time": body.scheduled_time.strip(),
        "note": body.note.strip(),
        "updated_by": current_user["nickname"],
        "updated_at": utc_now_iso(),
    }
    with get_conn() as conn:
        room_row, _ = _require_member(conn, room_id, current_user["id"])
        if room_row["status"] == "closed":
            raise HTTPException(status_code=400, detail="房间已关闭，无法更新联机约定")
        update_room_meetup(conn, room_id, meetup)
        parts = [f"联机方式：{meetup['connect_label']}"]
        if meetup["connect_detail"]:
            parts.append(f"房号/地址：{meetup['connect_detail']}")
        if meetup["voice_channel"]:
            parts.append(f"语音：{meetup['voice_channel']}")
        if meetup["scheduled_time"]:
            parts.append(f"时间：{meetup['scheduled_time']}")
        append_room_message(
            conn,
            room_id,
            sender_id=None,
            msg_type="system",
            content=f"{current_user['nickname']} 更新了开黑联机约定（{' · '.join(parts)}）",
        )
        snapshot = _build_room_snapshot(conn, room_id)
    room_hub.notify_room(room_id, "meetup_updated")
    return {"ok": True, "data": snapshot}


@router.post("/api/rooms/{room_id}/invite", dependencies=[Depends(require_rate_limit("room_write"))])
def invite_to_room(
    room_id: int,
    body: RoomInviteRequest,
    current_user: dict = Depends(get_current_user),
):
    with get_conn() as conn:
        room_row, members = _require_member(conn, room_id, current_user["id"])
        if room_row["status"] in ("locked", "closed"):
            raise HTTPException(status_code=400, detail="房间已锁定或已关闭，暂不能邀请新成员")
        if len(members) >= room_row["max_members"]:
            raise HTTPException(status_code=400, detail="房间人数已满")

        invitee_row = None
        if body.invitee_id is not None:
            invitee_row = get_user_row_by_id(conn, body.invitee_id)
        else:
            q = body.account.strip()
            if not q:
                raise HTTPException(status_code=400, detail="请指定要邀请的玩家")
            kind, ident = parse_steam_account_input(q)
            invitee_row = find_user_row_for_invite(conn, q, ident if kind == "steam_id" else None)

        if not invitee_row:
            raise HTTPException(status_code=404, detail="未找到该站内玩家")
        if invitee_row["id"] == current_user["id"]:
            raise HTTPException(status_code=400, detail="不能邀请自己")
        if invitee_row["id"] in {m["user_id"] for m in members}:
            raise HTTPException(status_code=400, detail="该玩家已经在房间中")

        if invitee_row["is_demo"]:
            join_team_room_instant(conn, room_id, invitee_row["id"])
            invite = create_room_invite(
                conn,
                room_id=room_id,
                inviter_id=current_user["id"],
                invitee_id=invitee_row["id"],
                message=body.message,
                status="accepted",
            )
            snapshot = _build_room_snapshot(conn, room_id)
            auto_accepted = True
        else:
            invite = create_room_invite(
                conn,
                room_id=room_id,
                inviter_id=current_user["id"],
                invitee_id=invitee_row["id"],
                message=body.message,
                status="pending",
            )
            append_room_message(
                conn,
                room_id,
                sender_id=None,
                msg_type="system",
                content=f"{current_user['nickname']} 向 {invitee_row['nickname']} 发送了入房邀请",
            )
            snapshot = _build_room_snapshot(conn, room_id)
            auto_accepted = False

    room_hub.notify_room(room_id, "member_joined" if auto_accepted else "invite_sent")
    return {
        "ok": True,
        "data": {
            "auto_accepted": auto_accepted,
            "invite": invite,
            "snapshot": snapshot,
        },
    }


@router.get("/api/invites")
def get_my_invites(
    status: str = Query(default="pending", pattern="^(pending|accepted|declined|cancelled|all)$"),
    current_user: dict = Depends(get_current_user),
):
    filter_status = None if status == "all" else status
    with get_conn() as conn:
        items = list_user_invites(conn, current_user["id"], status=filter_status)
        pending_count = len(list_user_invites(conn, current_user["id"], status="pending", limit=50))
    return {"ok": True, "data": {"items": items, "pending_count": pending_count}}


@router.post("/api/invites/{invite_id}/respond")
def respond_to_invite(
    invite_id: int,
    body: InviteRespondRequest,
    current_user: dict = Depends(get_current_user),
):
    with get_conn() as conn:
        inv = get_room_invite(conn, invite_id)
        if not inv:
            raise HTTPException(status_code=404, detail="入房邀请不存在")
        if inv["invitee_id"] != current_user["id"]:
            raise HTTPException(status_code=403, detail="无权处理他人的入房邀请")
        if inv["status"] != "pending":
            raise HTTPException(status_code=400, detail=f"该邀请已处理（状态：{inv['status']}）")

        room_id = inv["room_id"]
        if not body.accept:
            update_room_invite_status(conn, invite_id, "declined")
            return {
                "ok": True,
                "data": {"accepted": False, "invite": get_room_invite_view(conn, invite_id)},
            }

        room_row = get_room_row(conn, room_id)
        if not room_row:
            raise HTTPException(status_code=404, detail="目标组队房间已不存在")
        members = get_room_members_detailed(conn, room_id)
        already = any(m["user_id"] == current_user["id"] for m in members)
        if not already:
            if room_row["status"] in ("locked", "closed"):
                raise HTTPException(status_code=400, detail="目标房间已锁定或已关闭，无法加入")
            if len(members) >= room_row["max_members"]:
                raise HTTPException(status_code=400, detail="目标房间人数已满")
            join_team_room_instant(conn, room_id, current_user["id"])

        update_room_invite_status(conn, invite_id, "accepted")
        invite_view = get_room_invite_view(conn, invite_id)
        snapshot = _build_room_snapshot(conn, room_id)

    room_hub.notify_room(room_id, "member_joined")
    return {
        "ok": True,
        "data": {
            "accepted": True,
            "invite": invite_view,
            "snapshot": snapshot,
        },
    }


def _validate_ws_or_sse_token(token: Optional[str]) -> Optional[int]:
    if not token:
        return None
    try:
        payload = decode_access_token(token)
        return int(payload["sub"])
    except (ValueError, TypeError):
        return -1


@router.get("/api/rooms/{room_id}/events")
async def room_events_sse(
    room_id: int,
    token: Optional[str] = Query(default=None),
):
    if _validate_ws_or_sse_token(token) == -1:
        raise HTTPException(status_code=401, detail="无效的实时连接凭据")
    with get_conn() as conn:
        if not get_room_row(conn, room_id):
            raise HTTPException(status_code=404, detail="组队房间不存在")

    sub = room_hub.subscribe_sse(room_id)
    _, queue = sub

    async def event_stream():
        try:
            hello = json.dumps({"type": "connected", "room_id": room_id}, ensure_ascii=False)
            yield f"event: connected\ndata: {hello}\n\n"
            while True:
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield f"event: room_updated\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        except asyncio.CancelledError:
            raise
        finally:
            room_hub.unsubscribe_sse(room_id, sub)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.websocket("/api/rooms/{room_id}/ws")
async def room_websocket(
    websocket: WebSocket,
    room_id: int,
    token: Optional[str] = Query(default=None),
):
    if _validate_ws_or_sse_token(token) == -1:
        await websocket.close(code=4001)
        return
    with get_conn() as conn:
        if not get_room_row(conn, room_id):
            await websocket.close(code=4004)
            return

    await websocket.accept()
    sub = room_hub.subscribe_ws(room_id, websocket)
    try:
        await websocket.send_json({"type": "connected", "room_id": room_id})
        while True:
            raw = await websocket.receive_text()
            if raw.strip() == "ping":
                await websocket.send_json({"type": "pong", "room_id": room_id})
    except WebSocketDisconnect:
        pass
    finally:
        room_hub.unsubscribe_ws(room_id, sub)
