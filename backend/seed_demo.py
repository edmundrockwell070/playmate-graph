"""Seed ready-to-demo player accounts using existing synthetic player libraries."""
import os
import sqlite3
from collections import Counter
from pathlib import Path

from models import (
    add_room_candidate,
    create_team_room,
    create_user,
    get_user_row_by_username,
    join_team_room_instant,
    update_user_preferences,
    upsert_owned_library,
)
from security import hash_password

PROJECT_ROOT = Path(__file__).resolve().parents[1]
USER_GAME_TSV = PROJECT_ROOT / "data" / "out" / "user_game.tsv"
MR1_CLEAN_TSV = PROJECT_ROOT / "data" / "out" / "mr1_clean.tsv"

DEMO_PRESETS = [
    {
        "username": "demo_coop",
        "nickname": "联机搭子·阿哲",
        "synthetic_uid": "synthetic-u00007",
        "active_slot": "evening",
        "budget_usd": 20.0,
        "bio": "工作日晚上在线，偏爱合作联机和动作 Roguelike。",
    },
    {
        "username": "demo_builder",
        "nickname": "建造玩家·林溪",
        "synthetic_uid": "synthetic-u00000",
        "active_slot": "weekend",
        "budget_usd": 30.0,
        "bio": "周末长局玩家，喜欢沙盒建造、策略模拟与生存合作。",
    },
    {
        "username": "demo_action",
        "nickname": "开黑队友·陈默",
        "synthetic_uid": "synthetic-u00001",
        "active_slot": "evening",
        "budget_usd": 15.0,
        "bio": "预算 15 美元以内优先，拒绝优化太差的游戏。",
    },
    {
        "username": "demo_chill",
        "nickname": "休闲玩家·小夏",
        "synthetic_uid": "synthetic-u00002",
        "active_slot": "flexible",
        "budget_usd": 25.0,
        "bio": "时间较灵活，喜欢剧情冒险和轻量多人派对。",
    },
]


def load_synthetic_library(synthetic_uid: str) -> dict[str, int]:
    library: dict[str, int] = {}
    if not USER_GAME_TSV.is_file():
        return library
    with USER_GAME_TSV.open("r", encoding="utf-8") as stream:
        for line in stream:
            parts = line.rstrip("\r\n").split("\t")
            if len(parts) >= 3 and parts[0] == synthetic_uid:
                try:
                    minutes = max(0, int(float(parts[2])))
                except ValueError:
                    minutes = 0
                library[parts[1]] = minutes
    return library


def _load_game_tags_map() -> dict[str, list[str]]:
    tags_map: dict[str, list[str]] = {}
    if not MR1_CLEAN_TSV.is_file():
        return tags_map
    with MR1_CLEAN_TSV.open("r", encoding="utf-8") as stream:
        for line in stream:
            parts = line.rstrip("\r\n").split("\t")
            if len(parts) >= 7:
                tags_map[parts[0]] = [t.strip() for t in parts[6].split("|") if t.strip()]
    return tags_map


def infer_top_tags(library: dict[str, int], tags_map: dict[str, list[str]], limit: int = 6) -> list[str]:
    counts: Counter[str] = Counter()
    for appid, minutes in library.items():
        weight = 1 + min(5, minutes // 300)
        for tag in tags_map.get(appid, []):
            counts[tag] += weight
    return [tag for tag, _ in counts.most_common(limit)]


def seed_demo_users(conn: sqlite3.Connection) -> None:
    existing = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if existing > 0:
        return

    demo_password = os.environ.get("PLAYMATE_DEMO_PASSWORD", "playmate123")
    shared_hash = hash_password(demo_password)
    tags_map = _load_game_tags_map()

    for preset in DEMO_PRESETS:
        if get_user_row_by_username(conn, preset["username"]):
            continue
        user_row = create_user(
            conn,
            username=preset["username"],
            password_hash=shared_hash,
            nickname=preset["nickname"],
            active_slot=preset["active_slot"],
            bio=preset["bio"],
            is_demo=True,
        )
        library = load_synthetic_library(preset["synthetic_uid"])
        if library:
            upsert_owned_library(conn, user_row["id"], library, source="demo_clone")
            top_tags = infer_top_tags(library, tags_map)
            update_user_preferences(
                conn,
                user_row["id"],
                liked_tags=top_tags,
                budget_usd=preset["budget_usd"],
            )

    _seed_demo_rooms(conn)


def _seed_demo_rooms(conn: sqlite3.Connection) -> None:
    if conn.execute("SELECT COUNT(*) FROM team_rooms").fetchone()[0] > 0:
        return

    coop_owner = get_user_row_by_username(conn, "demo_coop")
    builder_member = get_user_row_by_username(conn, "demo_builder")
    action_owner = get_user_row_by_username(conn, "demo_action")

    if coop_owner:
        room1 = create_team_room(
            conn,
            owner_id=coop_owner["id"],
            title="下班轻松联机合作局（欢迎直接进房）",
            max_members=4,
            budget_usd=20.0,
            schedule_slot="evening",
            target_tags=["Co-op", "Multiplayer", "Action"],
            description="晚上 8 点后开黑，20 美元以内优先，拒绝优化太差的游戏。",
        )
        if builder_member:
            join_team_room_instant(conn, room1["id"], builder_member["id"])
        add_room_candidate(
            conn,
            room1["id"],
            "413150",
            added_by=coop_owner["id"],
            source="demo_seed",
            reason="口碑稳健的合作种田经典",
        )
        add_room_candidate(
            conn,
            room1["id"],
            "252490",
            added_by=coop_owner["id"],
            source="demo_seed",
            reason="高热度的多人建造生存游戏",
        )

    if action_owner:
        create_team_room(
            conn,
            owner_id=action_owner["id"],
            title="15 美元内高帧率开黑小队",
            max_members=3,
            budget_usd=15.0,
            schedule_slot="weekend",
            target_tags=["Co-op", "FPS", "Action"],
            description="周末下午连麦开黑，要求配置亲民、联机稳定。",
        )
