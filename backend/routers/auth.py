"""Authentication, SteamID 1-to-1 binding, library sync, and user game-state endpoints."""
import sqlite3
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

import steam_library
from db import get_conn
from rate_limit import extract_client_ip, login_guard, require_rate_limit
from models import (
    BindSteamRequest,
    ChangePasswordRequest,
    CloneDemoRequest,
    GameStateRequest,
    LoginRequest,
    RebindSteamRequest,
    RegisterRequest,
    SteamSyncRequest,
    UpdatePreferencesRequest,
    UpdateProfileRequest,
    bind_user_steam_id,
    create_user,
    delete_user_game_state,
    get_user_row_by_id,
    get_user_row_by_login_account,
    get_user_row_by_steam_id,
    get_user_row_by_username,
    list_user_game_states,
    serialize_public_user_profile,
    serialize_user_bundle,
    set_user_game_state,
    unbind_user_steam_id,
    update_user_password,
    update_user_preferences,
    update_user_profile,
    upsert_owned_library,
)
from security import (
    create_access_token,
    active_ban_until,
    get_current_user,
    hash_password,
    parse_steam_account_input,
    validate_username,
    verify_password,
)
from seed_demo import DEMO_PRESETS, load_synthetic_library

router = APIRouter(tags=["auth"])


def _catalog_games() -> dict:
    from service import get_service

    return get_service().games


def _resolve_steam_for_bind(raw_account: str) -> tuple[str, Optional[dict[str, int]]]:
    """Resolve a SteamID64 or Steam community profile URL.

    For 17-digit SteamID64 or /profiles/<id>, we don't require external network calls just to
    extract the SteamID64. For /id/<vanity> custom URLs, we call steam_library.read_library.
    """
    kind, parsed = parse_steam_account_input(raw_account)
    if kind == "steam_id":
        return parsed, None
    if kind == "vanity_url":
        try:
            steam_id, library = steam_library.read_library(parsed)
            return steam_id, library
        except steam_library.SteamLibraryError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.args[0]) from exc
    raise HTTPException(status_code=400, detail="请输入 17 位 SteamID64 或 Steam 社区个人主页链接")


def _try_sync_steam_library(
    conn: sqlite3.Connection,
    user_id: int,
    steam_id: str,
    prefetched_library: Optional[dict[str, int]] = None,
) -> dict:
    library = prefetched_library
    if library is None:
        try:
            _, library = steam_library.read_library(steam_id)
        except steam_library.SteamLibraryError as exc:
            return {"ok": False, "status": exc.status, "message": str(exc), "imported": 0, "matched": 0}

    imported = upsert_owned_library(conn, user_id, library, source="steam")
    catalog = _catalog_games()
    matched = sum(1 for appid in library if appid in catalog)
    return {"ok": True, "imported": imported, "matched": matched, "message": "Steam 游戏库同步成功"}


@router.post("/api/auth/register", dependencies=[Depends(require_rate_limit("auth_register", by_ip_only=True))])
def register(body: RegisterRequest):
    raw_account = body.account.strip()
    kind, parsed = parse_steam_account_input(raw_account)

    steam_id: Optional[str] = None
    prefetched_lib: Optional[dict[str, int]] = None

    if kind == "invalid_steam_url":
        raise HTTPException(status_code=400, detail="Steam 个人主页链接格式不正确")
    elif kind == "steam_id":
        steam_id = parsed
        username = parsed
    elif kind == "vanity_url":
        steam_id, prefetched_lib = _resolve_steam_for_bind(parsed)
        username = steam_id
    else:
        if not validate_username(parsed):
            raise HTTPException(
                status_code=400,
                detail="用户名需为 3–32 位字母、数字、下划线、点或短横线，或直接填写 17 位 SteamID64",
            )
        username = parsed
        if body.steam_account and body.steam_account.strip():
            steam_id, prefetched_lib = _resolve_steam_for_bind(body.steam_account.strip())

    nickname = (body.nickname or "").strip() or (f"Steam玩家_{steam_id[-4:]}" if steam_id else username)

    with get_conn() as conn:
        if get_user_row_by_username(conn, username):
            raise HTTPException(status_code=409, detail="该账号名已被注册")
        if steam_id and get_user_row_by_steam_id(conn, steam_id):
            raise HTTPException(status_code=409, detail="该 SteamID 已绑定其他账号，请直接登录")

        try:
            user_row = create_user(
                conn,
                username=username,
                password_hash=hash_password(body.password),
                nickname=nickname,
                steam_id=steam_id,
                active_slot=body.active_slot,
                bio=body.bio.strip(),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=409, detail="账号或 SteamID 已存在") from None

        steam_sync = None
        if steam_id:
            steam_sync = _try_sync_steam_library(conn, user_row["id"], steam_id, prefetched_lib)

        bundle = serialize_user_bundle(conn, user_row)
        token = create_access_token(bundle["id"], bundle["username"])

    return {
        "ok": True,
        "data": {
            "token": token,
            "token_type": "bearer",
            "user": bundle,
            "steam_sync": steam_sync,
        },
    }


@router.post("/api/auth/login", dependencies=[Depends(require_rate_limit("auth_login", by_ip_only=True))])
def login(body: LoginRequest, request: Request):
    raw_account = body.account.strip()
    client_ip = extract_client_ip(request)
    login_guard.assert_allowed(client_ip, raw_account)

    kind, parsed = parse_steam_account_input(raw_account)
    parsed_steam_id = parsed if kind == "steam_id" else None

    with get_conn() as conn:
        user_row = get_user_row_by_login_account(conn, raw_account, parsed_steam_id)
        if not user_row or not verify_password(body.password, user_row["password_hash"]):
            login_guard.record_failure(client_ip, raw_account)
            raise HTTPException(status_code=401, detail="账号/SteamID 或密码错误")
        login_guard.record_success(client_ip, raw_account)
        banned_until = user_row["banned_until"] if "banned_until" in user_row.keys() else None
        if active_ban_until({"banned_until": banned_until}):
            raise HTTPException(status_code=403, detail=f"账号已被封禁至 {banned_until}，如有疑问请联系管理员")
        bundle = serialize_user_bundle(conn, user_row)
        token = create_access_token(bundle["id"], bundle["username"])

    return {
        "ok": True,
        "data": {
            "token": token,
            "token_type": "bearer",
            "user": bundle,
        },
    }


@router.get("/api/me")
def me(current_user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        user_row = get_user_row_by_id(conn, current_user["id"])
        bundle = serialize_user_bundle(conn, user_row)
    return {"ok": True, "data": bundle}


@router.put("/api/me/profile")
def update_profile(body: UpdateProfileRequest, current_user: dict = Depends(get_current_user)):
    if body.nickname is not None and not body.nickname.strip():
        raise HTTPException(status_code=400, detail="昵称不能为空")
    with get_conn() as conn:
        user_row = update_user_profile(
            conn,
            current_user["id"],
            nickname=body.nickname,
            active_slot=body.active_slot,
            bio=body.bio,
        )
        bundle = serialize_user_bundle(conn, user_row)
    return {"ok": True, "data": bundle}


@router.put("/api/me/preferences")
def update_preferences(body: UpdatePreferencesRequest, current_user: dict = Depends(get_current_user)):
    fields = body.model_fields_set
    clear_budget = "budget_usd" in fields and body.budget_usd is None
    with get_conn() as conn:
        update_user_preferences(
            conn,
            current_user["id"],
            liked_tags=body.liked_tags,
            budget_usd=body.budget_usd,
            clear_budget=clear_budget,
            avoid_aspects=body.avoid_aspects,
        )
        user_row = get_user_row_by_id(conn, current_user["id"])
        bundle = serialize_user_bundle(conn, user_row)
    return {"ok": True, "data": bundle}


@router.post("/api/me/bind-steam", dependencies=[Depends(require_rate_limit("steam_sync"))])
def bind_steam(body: BindSteamRequest, current_user: dict = Depends(get_current_user)):
    steam_id, prefetched_lib = _resolve_steam_for_bind(body.account)
    with get_conn() as conn:
        user_row = get_user_row_by_id(conn, current_user["id"])
        if user_row["steam_id"] and user_row["steam_id"] != steam_id:
            raise HTTPException(
                status_code=409,
                detail=f"当前账号已绑定 SteamID {user_row['steam_id']}（一个账号仅对应一个 SteamID）",
            )
        owner = get_user_row_by_steam_id(conn, steam_id)
        if owner and owner["id"] != current_user["id"]:
            raise HTTPException(status_code=409, detail="该 SteamID 已被其他账号绑定")
        if not user_row["steam_id"]:
            bind_user_steam_id(conn, current_user["id"], steam_id)
        steam_sync = _try_sync_steam_library(conn, current_user["id"], steam_id, prefetched_lib)
        updated_row = get_user_row_by_id(conn, current_user["id"])
        bundle = serialize_user_bundle(conn, updated_row)

    return {
        "ok": True,
        "data": {
            "user": bundle,
            "steam_sync": steam_sync,
        },
    }


@router.post("/api/me/password", dependencies=[Depends(require_rate_limit("password_change"))])
def change_password(body: ChangePasswordRequest, current_user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        user_row = get_user_row_by_id(conn, current_user["id"])
        if user_row["is_demo"]:
            raise HTTPException(status_code=400, detail="共享演示账号不支持修改密码，请注册个人账号")
        if not verify_password(body.current_password, user_row["password_hash"]):
            raise HTTPException(status_code=400, detail="当前密码不正确")
        if body.new_password == body.current_password:
            raise HTTPException(status_code=400, detail="新密码不能与原密码相同")
        update_user_password(conn, current_user["id"], hash_password(body.new_password))
    return {"ok": True, "data": {"message": "密码修改成功，请妥善保管新密码"}}


@router.post("/api/me/rebind-steam", dependencies=[Depends(require_rate_limit("steam_sync"))])
def rebind_steam(body: RebindSteamRequest, current_user: dict = Depends(get_current_user)):
    steam_id, prefetched_lib = _resolve_steam_for_bind(body.account)
    with get_conn() as conn:
        user_row = get_user_row_by_id(conn, current_user["id"])
        owner = get_user_row_by_steam_id(conn, steam_id)
        if owner and owner["id"] != current_user["id"]:
            raise HTTPException(status_code=409, detail="该 SteamID 已被其他账号绑定")
        prev_steam = user_row["steam_id"]
        if prev_steam and prev_steam != steam_id and body.replace_steam_library:
            unbind_user_steam_id(conn, current_user["id"], clear_steam_library=True)
        if prev_steam != steam_id:
            bind_user_steam_id(conn, current_user["id"], steam_id)
        steam_sync = _try_sync_steam_library(conn, current_user["id"], steam_id, prefetched_lib)
        updated_row = get_user_row_by_id(conn, current_user["id"])
        bundle = serialize_user_bundle(conn, updated_row)

    return {
        "ok": True,
        "data": {
            "user": bundle,
            "steam_sync": steam_sync,
            "previous_steam_id": prev_steam,
        },
    }


@router.delete("/api/me/steam")
def unbind_steam(
    clear_steam_library: bool = Query(default=True),
    current_user: dict = Depends(get_current_user),
):
    with get_conn() as conn:
        user_row = get_user_row_by_id(conn, current_user["id"])
        prev_steam = user_row["steam_id"]
        if not prev_steam:
            raise HTTPException(status_code=400, detail="当前账号尚未绑定 SteamID")
        unbind_user_steam_id(conn, current_user["id"], clear_steam_library=clear_steam_library)
        updated_row = get_user_row_by_id(conn, current_user["id"])
        bundle = serialize_user_bundle(conn, updated_row)

    return {
        "ok": True,
        "data": {
            "user": bundle,
            "unbound_steam_id": prev_steam,
        },
    }


@router.post("/api/me/steam-sync", dependencies=[Depends(require_rate_limit("steam_sync"))])
def sync_steam(body: Optional[SteamSyncRequest] = None, current_user: dict = Depends(get_current_user)):
    account = body.account.strip() if body and body.account else None
    with get_conn() as conn:
        user_row = get_user_row_by_id(conn, current_user["id"])
        target = account or user_row["steam_id"]
        if not target:
            raise HTTPException(status_code=400, detail="当前账号尚未绑定 SteamID，请先绑定")

        if account:
            steam_id, prefetched_lib = _resolve_steam_for_bind(account)
            if user_row["steam_id"] and user_row["steam_id"] != steam_id:
                raise HTTPException(
                    status_code=409,
                    detail=f"当前账号已绑定 SteamID {user_row['steam_id']}，不能同步其他 SteamID",
                )
            if not user_row["steam_id"]:
                owner = get_user_row_by_steam_id(conn, steam_id)
                if owner and owner["id"] != current_user["id"]:
                    raise HTTPException(status_code=409, detail="该 SteamID 已被其他账号绑定")
                bind_user_steam_id(conn, current_user["id"], steam_id)
        else:
            steam_id, prefetched_lib = user_row["steam_id"], None

        try:
            _, library = (
                (steam_id, prefetched_lib)
                if prefetched_lib is not None
                else steam_library.read_library(steam_id)
            )
        except steam_library.SteamLibraryError as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc)) from exc

        imported = upsert_owned_library(conn, current_user["id"], library, source="steam")
        catalog = _catalog_games()
        matched = sum(1 for appid in library if appid in catalog)
        updated_row = get_user_row_by_id(conn, current_user["id"])
        bundle = serialize_user_bundle(conn, updated_row)

    return {
        "ok": True,
        "data": {
            "user": bundle,
            "steam_sync": {"ok": True, "imported": imported, "matched": matched},
        },
    }


@router.get("/api/me/demo-profiles")
def demo_profiles():
    return {
        "ok": True,
        "data": [
            {
                "username": p["username"],
                "nickname": p["nickname"],
                "synthetic_uid": p["synthetic_uid"],
                "active_slot": p["active_slot"],
                "bio": p["bio"],
            }
            for p in DEMO_PRESETS
        ],
    }


@router.post("/api/me/clone-demo")
def clone_demo_profile(body: CloneDemoRequest, current_user: dict = Depends(get_current_user)):
    library = load_synthetic_library(body.synthetic_uid)
    if not library:
        from service import get_service

        raw_set = get_service().src.user_games.get(body.synthetic_uid)
        if not raw_set:
            raise HTTPException(status_code=404, detail=f"未找到演示画像 {body.synthetic_uid}")
        library = dict.fromkeys(raw_set, 120)

    catalog = _catalog_games()
    with get_conn() as conn:
        imported = upsert_owned_library(
            conn,
            current_user["id"],
            library,
            source="demo_clone",
            replace_source="demo_clone" if body.replace_demo_owned else None,
        )
        matched = sum(1 for appid in library if appid in catalog)
        user_row = get_user_row_by_id(conn, current_user["id"])
        bundle = serialize_user_bundle(conn, user_row)

    return {
        "ok": True,
        "data": {
            "user": bundle,
            "imported": imported,
            "matched": matched,
            "synthetic_uid": body.synthetic_uid,
        },
    }


@router.get("/api/me/game-states")
def get_game_states(
    status: Optional[str] = Query(default=None, pattern="^(owned|wishlist|ignored)$"),
    current_user: dict = Depends(get_current_user),
):
    with get_conn() as conn:
        rows = list_user_game_states(conn, current_user["id"], status=status)
    catalog = _catalog_games()
    enriched = []
    for row in rows:
        game = catalog.get(row["appid"])
        enriched.append(
            {
                **row,
                "name": game["name"] if game else row["appid"],
                "price_usd": game.get("price_usd") if game else None,
                "coop": game.get("coop", 0) if game else 0,
                "multiplayer": game.get("multiplayer", 0) if game else 0,
                "tags": game.get("tags_list", [])[:6] if game else [],
                "in_catalog": game is not None,
            }
        )
    return {"ok": True, "data": {"total": len(enriched), "items": enriched}}


@router.put("/api/me/game-states/{appid}")
def upsert_game_state(
    appid: str,
    body: GameStateRequest,
    current_user: dict = Depends(get_current_user),
):
    if not appid.isdigit():
        raise HTTPException(status_code=400, detail="无效的游戏 AppID")
    with get_conn() as conn:
        set_user_game_state(
            conn,
            current_user["id"],
            appid,
            status=body.status,
            playtime_minutes=body.playtime_minutes,
            source="manual",
        )
        user_row = get_user_row_by_id(conn, current_user["id"])
        bundle = serialize_user_bundle(conn, user_row)
    return {"ok": True, "data": {"appid": appid, "status": body.status, "user": bundle}}


@router.delete("/api/me/game-states/{appid}")
def remove_game_state(appid: str, current_user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        removed = delete_user_game_state(conn, current_user["id"], appid)
        user_row = get_user_row_by_id(conn, current_user["id"])
        bundle = serialize_user_bundle(conn, user_row)
    return {"ok": True, "data": {"appid": appid, "removed": removed, "user": bundle}}


@router.get("/api/users/{user_id}/profile")
def public_user_profile(user_id: int):
    catalog = _catalog_games()
    with get_conn() as conn:
        user_row = get_user_row_by_id(conn, user_id)
        if not user_row:
            raise HTTPException(status_code=404, detail="未找到该用户")
        profile = serialize_public_user_profile(conn, user_row, catalog_games=catalog)
    return {"ok": True, "data": profile}
