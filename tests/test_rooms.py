"""Tests for public team lobby, instant join, tag-only members, AI room advisor, live voting, and majority lock."""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

os.environ["DATA_MODE"] = "local"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import db
from app import app


class RoomSystemTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._prev_db = os.environ.get("PLAYMATE_DB_PATH")
        self._prev_secret = os.environ.get("PLAYMATE_JWT_SECRET")
        self._prev_llm_key = os.environ.get("LLM_API_KEY")
        os.environ["PLAYMATE_DB_PATH"] = str(Path(self._tmpdir.name) / "test_rooms.db")
        os.environ["PLAYMATE_JWT_SECRET"] = "test-secret-for-rooms"
        os.environ["LLM_API_KEY"] = ""
        self._env_patcher = patch("ai.config._read_env_files", return_value={})
        self._env_patcher.start()
        db.reset_db_cache()

    def tearDown(self):
        self._env_patcher.stop()
        db.reset_db_cache()
        for key, prev in (
            ("PLAYMATE_DB_PATH", self._prev_db),
            ("PLAYMATE_JWT_SECRET", self._prev_secret),
            ("LLM_API_KEY", self._prev_llm_key),
        ):
            if prev is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prev
        self._tmpdir.cleanup()

    def _req(self, method: str, path: str, token: str | None = None, **kwargs):
        headers = dict(kwargs.pop("headers", {}))
        if token:
            headers["Authorization"] = f"Bearer {token}"

        async def _send():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                return await client.request(method, path, headers=headers, **kwargs)

        return asyncio.run(_send())

    def _login(self, account: str, password: str = "playmate123") -> tuple[str, dict]:
        res = self._req("POST", "/api/auth/login", json={"account": account, "password": password})
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()["data"]
        return data["token"], data["user"]

    def _register(self, username: str, password: str = "password123") -> tuple[str, dict]:
        res = self._req("POST", "/api/auth/register", json={"account": username, "password": password})
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()["data"]
        return data["token"], data["user"]

    def test_public_lobby_instant_join_capacity_and_owner_handoff(self):
        # Seeded rooms are visible publicly without auth
        lobby = self._req("GET", "/api/rooms")
        self.assertEqual(lobby.status_code, 200)
        self.assertGreaterEqual(lobby.json()["data"]["total"], 2)
        self.assertTrue(all(r["is_public"] and r["join_policy"] == "instant" for r in lobby.json()["data"]["items"]))

        tok_a, user_a = self._login("demo_coop")
        tok_b, user_b = self._login("demo_action")
        tok_c, _ = self._login("demo_chill")

        # Create 2-slot room
        created = self._req(
            "POST",
            "/api/rooms",
            token=tok_a,
            json={"title": "双人速通房", "max_members": 2, "budget_usd": 20.0, "target_tags": ["Co-op"]},
        )
        self.assertEqual(created.status_code, 200, created.text)
        room_id = created.json()["data"]["room"]["id"]

        # Instant join without approval
        joined_b = self._req("POST", f"/api/rooms/{room_id}/join", token=tok_b)
        self.assertEqual(joined_b.status_code, 200, joined_b.text)
        self.assertEqual(joined_b.json()["data"]["status"], "joined")
        self.assertEqual(joined_b.json()["data"]["room"]["member_count"], 2)

        # 3rd player blocked when full
        full_c = self._req("POST", f"/api/rooms/{room_id}/join", token=tok_c)
        self.assertEqual(full_c.status_code, 400)

        # Owner A leaves -> B becomes owner automatically
        left_a = self._req("POST", f"/api/rooms/{room_id}/leave", token=tok_a)
        self.assertEqual(left_a.status_code, 200)
        self.assertFalse(left_a.json()["data"]["room_closed"])
        self.assertEqual(left_a.json()["data"]["room"]["owner_id"], user_b["id"])

        # Last member B leaves -> room closed
        left_b = self._req("POST", f"/api/rooms/{room_id}/leave", token=tok_b)
        self.assertEqual(left_b.status_code, 200)
        self.assertTrue(left_b.json()["data"]["room_closed"])

    def test_tag_only_member_and_any_member_ai_advisor_with_live_voting(self):
        tok_a, user_a = self._login("demo_coop")
        # Create tag-only user B (no owned games, only liked_tags) per requirement #5
        tok_b, user_b = self._register("tag_only_player")
        self._req(
            "PUT",
            "/api/me/preferences",
            token=tok_b,
            json={"liked_tags": ["Co-op", "Farming Sim", "Survival"], "budget_usd": 20.0, "avoid_aspects": ["performance"]},
        )
        # User A ignores Rust (252490) -> must be excluded from room recommendations
        self._req("PUT", "/api/me/game-states/252490", token=tok_a, json={"status": "ignored"})

        created = self._req(
            "POST",
            "/api/rooms",
            token=tok_a,
            json={"title": "标签冷启动联机局", "max_members": 3, "budget_usd": 25.0, "target_tags": ["Co-op"]},
        )
        room_id = created.json()["data"]["room"]["id"]
        self._req("POST", f"/api/rooms/{room_id}/join", token=tok_b)

        # Room recommendation scores BOTH demo_coop and tag_only_player
        rec = self._req("POST", f"/api/rooms/{room_id}/recommend", token=tok_b, json={"strategy": "least_misery"})
        self.assertEqual(rec.status_code, 200, rec.text)
        rec_data = rec.json()["data"]
        self.assertEqual(rec_data["profile_count"], 2)
        self.assertGreater(len(rec_data["items"]), 0)
        self.assertNotIn("252490", [item["appid"] for item in rec_data["items"]])
        first_members = {m["user_id"]: m for m in rec_data["items"][0]["members"]}
        self.assertIsNotNone(first_members[user_b["id"]]["score"])
        self.assertFalse(first_members[user_b["id"]]["owned"])

        # Requirement #3: non-owner member B can call in-room AI advisor
        advise = self._req(
            "POST",
            f"/api/rooms/{room_id}/ai-advise",
            token=tok_b,
            json={"prompt": "我们配置一般，找个联机稳定的游戏", "auto_add_candidates": True},
        )
        self.assertEqual(advise.status_code, 200, advise.text)
        adv_data = advise.json()["data"]
        self.assertEqual(adv_data["message"]["msg_type"], "ai_proposal")
        self.assertGreater(len(adv_data["advice"]["proposals"]), 0)
        self.assertGreater(len(adv_data["snapshot"]["candidates"]), 0)

        # Live candidate voting (+1, -1, 0 withdraw)
        cand_appid = adv_data["snapshot"]["candidates"][0]["appid"]
        v1 = self._req("POST", f"/api/rooms/{room_id}/vote", token=tok_a, json={"appid": cand_appid, "score": 1})
        self.assertEqual(v1.status_code, 200)
        v2 = self._req("POST", f"/api/rooms/{room_id}/vote", token=tok_b, json={"appid": cand_appid, "score": -1})
        self.assertEqual(v2.status_code, 200)
        by_app = {c["appid"]: c for c in v2.json()["data"]["candidates"]}
        self.assertEqual(by_app[cand_appid]["upvotes"], 1)
        self.assertEqual(by_app[cand_appid]["downvotes"], 1)
        self.assertEqual(by_app[cand_appid]["net_score"], 0)

        # Change B's vote to +1
        v3 = self._req("POST", f"/api/rooms/{room_id}/vote", token=tok_b, json={"appid": cand_appid, "score": 1})
        by_app3 = {c["appid"]: c for c in v3.json()["data"]["candidates"]}
        self.assertEqual(by_app3[cand_appid]["net_score"], 2)

        # Candidate mates endpoint returns other registered users outside room
        mates = self._req("GET", f"/api/rooms/{room_id}/candidate-mates", token=tok_a)
        self.assertEqual(mates.status_code, 200)
        mate_ids = {m["user_id"] for m in mates.json()["data"]["items"]}
        self.assertNotIn(user_a["id"], mate_ids)
        self.assertNotIn(user_b["id"], mate_ids)

    def test_majority_lock_proposal_approval_and_rejection_flow(self):
        tok_a, _ = self._register("human_a")
        tok_b, user_b = self._register("human_b")
        tok_c, _ = self._register("human_c")
        tok_d, _ = self._register("human_d")

        created = self._req(
            "POST",
            "/api/rooms",
            token=tok_a,
            json={"title": "四人投票锁定测试", "max_members": 4, "target_tags": ["Co-op"]},
        )
        room_id = created.json()["data"]["room"]["id"]

        # Solo member cannot start lock proposal
        solo_prop = self._req("POST", f"/api/rooms/{room_id}/lock-proposal", token=tok_a, json={"appid": "413150"})
        self.assertEqual(solo_prop.status_code, 400)

        # B and C join -> 3-person room (other_count=2, needed_agree=2)
        self._req("POST", f"/api/rooms/{room_id}/join", token=tok_b)
        self._req("POST", f"/api/rooms/{room_id}/join", token=tok_c)

        # Any member (non-owner B) can propose locking game 252490
        prop1 = self._req("POST", f"/api/rooms/{room_id}/lock-proposal", token=tok_b, json={"appid": "252490"})
        self.assertEqual(prop1.status_code, 200, prop1.text)
        lp1 = prop1.json()["data"]["lock_proposal"]
        self.assertEqual(lp1["proposer_id"], user_b["id"])
        self.assertEqual(lp1["status"], "pending")
        self.assertEqual(lp1["other_count"], 2)
        self.assertEqual(lp1["needed_agree"], 2)

        # Proposer cannot vote on own proposal
        self.assertEqual(
            self._req("POST", f"/api/rooms/{room_id}/lock-proposal/respond", token=tok_b, json={"agree": True}).status_code,
            400,
        )
        # Duplicate lock proposal blocked while pending
        self.assertEqual(
            self._req("POST", f"/api/rooms/{room_id}/lock-proposal", token=tok_a, json={"appid": "413150"}).status_code,
            409,
        )

        # A disagrees -> in 2 remaining members, passing (>50%, i.e. 2/2) is now impossible -> rejected
        rej = self._req("POST", f"/api/rooms/{room_id}/lock-proposal/respond", token=tok_a, json={"agree": False})
        self.assertEqual(rej.status_code, 200, rej.text)
        self.assertEqual(rej.json()["data"]["lock_proposal"]["status"], "rejected")
        self.assertEqual(rej.json()["data"]["room"]["status"], "voting")

        # D joins -> 4-person room (proposer C + 3 others -> other_count=3, needed_agree=2)
        self._req("POST", f"/api/rooms/{room_id}/join", token=tok_d)
        prop2 = self._req("POST", f"/api/rooms/{room_id}/lock-proposal", token=tok_c, json={"appid": "413150"})
        self.assertEqual(prop2.status_code, 200)
        self.assertEqual(prop2.json()["data"]["lock_proposal"]["other_count"], 3)
        self.assertEqual(prop2.json()["data"]["lock_proposal"]["needed_agree"], 2)

        # 1st agree (A) -> still pending (1/3)
        r_a = self._req("POST", f"/api/rooms/{room_id}/lock-proposal/respond", token=tok_a, json={"agree": True})
        self.assertEqual(r_a.json()["data"]["lock_proposal"]["status"], "pending")
        self.assertEqual(r_a.json()["data"]["room"]["status"], "voting")

        # 2nd agree (D) -> 2/3 > 50% -> room locks automatically!
        r_d = self._req("POST", f"/api/rooms/{room_id}/lock-proposal/respond", token=tok_d, json={"agree": True})
        self.assertEqual(r_d.status_code, 200)
        self.assertEqual(r_d.json()["data"]["lock_proposal"]["status"], "approved")
        self.assertEqual(r_d.json()["data"]["room"]["status"], "locked")
        self.assertEqual(r_d.json()["data"]["room"]["locked_appid"], "413150")

        # Incremental message polling works
        msgs_all = self._req("GET", f"/api/rooms/{room_id}/messages")
        self.assertEqual(msgs_all.status_code, 200)
        all_items = msgs_all.json()["data"]
        self.assertGreater(len(all_items), 3)
        last_id = all_items[-1]["id"]
        msgs_inc = self._req("GET", f"/api/rooms/{room_id}/messages?after_id={last_id}")
        self.assertEqual(msgs_inc.json()["data"], [])

    def test_demo_bot_members_auto_agree_without_blocking_humans(self):
        # Case 1: 1 human joins seeded room #1 (which has 2 demo bots) -> human proposes -> bots auto-agree -> locks!
        tok_h1, _ = self._register("solo_human_in_demo")
        self._req("POST", "/api/rooms/1/join", token=tok_h1)
        lock1 = self._req("POST", "/api/rooms/1/lock-proposal", token=tok_h1, json={"appid": "413150"})
        self.assertEqual(lock1.status_code, 200, lock1.text)
        self.assertEqual(lock1.json()["data"]["room"]["status"], "locked")
        self.assertEqual(lock1.json()["data"]["lock_proposal"]["status"], "approved")

        # Case 2: 2 humans join seeded room #2 (demo_action bot + human A + human B)
        # Human A proposes -> bot auto-agrees, still waits for Human B (not bypassed!) -> Human B agrees -> locks!
        tok_ha, _ = self._register("real_player_a")
        tok_hb, _ = self._register("real_player_b")
        self._req("POST", "/api/rooms/2/join", token=tok_ha)
        self._req("POST", "/api/rooms/2/join", token=tok_hb)
        prop = self._req("POST", "/api/rooms/2/lock-proposal", token=tok_ha, json={"appid": "730"})
        self.assertEqual(prop.status_code, 200, prop.text)
        lp = prop.json()["data"]["lock_proposal"]
        self.assertEqual(lp["status"], "pending")
        self.assertEqual(lp["other_count"], 1)
        self.assertEqual(lp["needed_agree"], 1)
        self.assertTrue(any(r["is_demo"] and r["agree"] for r in lp["responses"]))

        done = self._req("POST", "/api/rooms/2/lock-proposal/respond", token=tok_hb, json={"agree": True})
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual(done.json()["data"]["room"]["status"], "locked")
        self.assertEqual(done.json()["data"]["room"]["locked_appid"], "730")

    @patch("ai.agent._call_chat_completion")
    def test_room_ai_advisor_with_mock_llm(self, mock_llm):
        os.environ["LLM_API_KEY"] = "sk-mock-room"
        mock_llm.return_value = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "推荐《Stardew Valley》，全队契合度高且联机口碑稳定。",
                    }
                }
            ]
        }
        tok_a, _ = self._login("demo_coop")
        tok_b, _ = self._login("demo_builder")
        created = self._req("POST", "/api/rooms", token=tok_a, json={"title": "Mock LLM 房间测试", "max_members": 3})
        room_id = created.json()["data"]["room"]["id"]
        self._req("POST", f"/api/rooms/{room_id}/join", token=tok_b)

        res = self._req("POST", f"/api/rooms/{room_id}/ai-advise", token=tok_b, json={"prompt": "找一个合作游戏"})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["data"]["advice"]["mode"], "llm")
        self.assertIn("Stardew Valley", res.json()["data"]["message"]["content"])

    def test_room_ai_advisor_honors_custom_genre_exclusion_and_budget_prompt(self):
        from service import get_service

        svc = get_service()
        tok_a, _ = self._login("demo_coop")
        tok_b, _ = self._login("demo_builder")
        created = self._req(
            "POST",
            "/api/rooms",
            token=tok_a,
            json={"title": "定制需求 AI 参谋测试", "max_members": 3},
        )
        room_id = created.json()["data"]["room"]["id"]
        self._req("POST", f"/api/rooms/{room_id}/join", token=tok_b)

        res = self._req(
            "POST",
            f"/api/rooms/{room_id}/ai-advise",
            token=tok_b,
            json={"prompt": "推荐合作生存游戏，预算20美元以内，不要恐怖"},
        )
        self.assertEqual(res.status_code, 200, res.text)
        proposals = res.json()["data"]["advice"]["proposals"]
        self.assertGreater(len(proposals), 0)
        for p in proposals:
            g = svc.games[p["appid"]]
            tags = set(g["tags_list"])
            self.assertTrue(g.get("coop") or g.get("multiplayer"))
            self.assertTrue("Survival" in tags or "Open World Survival Craft" in tags)
            self.assertNotIn("Horror", tags)
            self.assertNotIn("Psychological Horror", tags)
            if not g.get("is_free"):
                self.assertIsNotNone(g.get("price_usd"))
                self.assertLessEqual(g["price_usd"], 20.0)

    def test_public_user_profile_and_post_lock_meetup_plan(self):
        tok_a, user_a = self._login("demo_coop")
        tok_b, user_b = self._register("76561198012345678")
        tok_out, _ = self._login("demo_chill")

        # 1. Public user profile endpoint (excludes sensitive fields)
        prof_a = self._req("GET", f"/api/users/{user_a['id']}/profile", token=tok_b)
        self.assertEqual(prof_a.status_code, 200, prof_a.text)
        pdata = prof_a.json()["data"]
        self.assertEqual(pdata["id"], user_a["id"])
        self.assertNotIn("password_hash", pdata)
        self.assertIn("preferences", pdata)
        self.assertIn("sample_coop_games", pdata)
        self.assertGreater(len(pdata["sample_coop_games"]), 0)

        prof_b = self._req("GET", f"/api/users/{user_b['id']}/profile", token=tok_a)
        self.assertEqual(prof_b.status_code, 200, prof_b.text)
        self.assertEqual(prof_b.json()["data"]["steam_id"], "76561198012345678")
        self.assertEqual(
            prof_b.json()["data"]["steam_profile_url"],
            "https://steamcommunity.com/profiles/76561198012345678",
        )

        missing = self._req("GET", "/api/users/999999/profile", token=tok_a)
        self.assertEqual(missing.status_code, 404)

        # 2. Room snapshot exposes members' steam_id & steam_profile_url
        created = self._req(
            "POST",
            "/api/rooms",
            token=tok_a,
            json={"title": "联机准备测试房", "max_members": 3, "candidate_appids": ["413150"]},
        )
        self.assertEqual(created.status_code, 200, created.text)
        room_id = created.json()["data"]["room"]["id"]
        joined = self._req("POST", f"/api/rooms/{room_id}/join", token=tok_b)
        self.assertEqual(joined.status_code, 200, joined.text)

        members_by_id = {m["user_id"]: m for m in joined.json()["data"]["members"]}
        self.assertEqual(members_by_id[user_b["id"]]["steam_id"], "76561198012345678")
        self.assertEqual(
            members_by_id[user_b["id"]]["steam_profile_url"],
            "https://steamcommunity.com/profiles/76561198012345678",
        )

        # Lock game first (demo_coop + user_b -> user_b agrees to lock)
        self._req("POST", f"/api/rooms/{room_id}/lock-proposal", token=tok_a, json={"appid": "413150"})
        locked = self._req("POST", f"/api/rooms/{room_id}/lock-proposal/respond", token=tok_b, json={"agree": True})
        self.assertEqual(locked.status_code, 200, locked.text)
        self.assertEqual(locked.json()["data"]["room"]["status"], "locked")

        # 3. Non-member cannot update meetup plan; member can save and persist
        forbidden = self._req(
            "PUT",
            f"/api/rooms/{room_id}/meetup",
            token=tok_out,
            json={"connect_mode": "lobby_code", "connect_detail": "8899"},
        )
        self.assertEqual(forbidden.status_code, 403)

        updated = self._req(
            "PUT",
            f"/api/rooms/{room_id}/meetup",
            token=tok_b,
            json={
                "connect_mode": "lobby_code",
                "connect_detail": "8899",
                "voice_channel": "KOOK #4510",
                "scheduled_time": "今晚 20:30",
                "note": "先加我 Steam 好友再输入房间码",
            },
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        meetup = updated.json()["data"]["room"]["meetup"]
        self.assertEqual(meetup["connect_mode"], "lobby_code")
        self.assertEqual(meetup["connect_label"], "游戏内房间号/密码")
        self.assertEqual(meetup["connect_detail"], "8899")
        self.assertEqual(meetup["voice_channel"], "KOOK #4510")
        self.assertEqual(meetup["scheduled_time"], "今晚 20:30")

        fetched = self._req("GET", f"/api/rooms/{room_id}", token=tok_a)
        self.assertEqual(fetched.status_code, 200, fetched.text)
        self.assertEqual(fetched.json()["data"]["room"]["meetup"]["connect_detail"], "8899")

    def test_owner_kick_unlock_and_close_room_controls(self):
        tok_owner, user_owner = self._register("room_boss_a")
        tok_m1, user_m1 = self._register("room_mate_b")
        tok_m2, user_m2 = self._register("room_mate_c")

        created = self._req(
            "POST",
            "/api/rooms",
            token=tok_owner,
            json={"title": "房主权限测试房", "max_members": 4, "candidate_appids": ["413150"]},
        )
        self.assertEqual(created.status_code, 200, created.text)
        room_id = created.json()["data"]["room"]["id"]
        self._req("POST", f"/api/rooms/{room_id}/join", token=tok_m1)
        self._req("POST", f"/api/rooms/{room_id}/join", token=tok_m2)

        # Non-owner cannot kick, close, or unlock
        self.assertEqual(
            self._req("POST", f"/api/rooms/{room_id}/kick", token=tok_m1, json={"user_id": user_m2["id"]}).status_code,
            403,
        )
        self.assertEqual(self._req("POST", f"/api/rooms/{room_id}/close", token=tok_m1).status_code, 403)

        # Start lock proposal by m2, then owner kicks m2 -> proposal cancelled and m2 removed
        self._req("POST", f"/api/rooms/{room_id}/vote", token=tok_m2, json={"appid": "413150", "score": 1})
        self._req("POST", f"/api/rooms/{room_id}/lock-proposal", token=tok_m2, json={"appid": "413150"})
        kicked = self._req(
            "POST", f"/api/rooms/{room_id}/kick", token=tok_owner, json={"user_id": user_m2["id"]}
        )
        self.assertEqual(kicked.status_code, 200, kicked.text)
        kdata = kicked.json()["data"]
        self.assertEqual([m["user_id"] for m in kdata["members"]], [user_owner["id"], user_m1["id"]])
        self.assertEqual(kdata["lock_proposal"]["status"], "cancelled")

        # Owner locks game, then unlocks to re-pick
        self._req("POST", f"/api/rooms/{room_id}/lock-proposal", token=tok_owner, json={"appid": "413150"})
        locked = self._req(
            "POST", f"/api/rooms/{room_id}/lock-proposal/respond", token=tok_m1, json={"agree": True}
        )
        self.assertEqual(locked.json()["data"]["room"]["status"], "locked")

        self.assertEqual(self._req("POST", f"/api/rooms/{room_id}/unlock", token=tok_m1).status_code, 403)
        unlocked = self._req("POST", f"/api/rooms/{room_id}/unlock", token=tok_owner)
        self.assertEqual(unlocked.status_code, 200, unlocked.text)
        self.assertEqual(unlocked.json()["data"]["room"]["status"], "voting")
        self.assertIsNone(unlocked.json()["data"]["room"]["locked_appid"])

        # Owner closes room -> subsequent message/vote blocked
        closed = self._req("POST", f"/api/rooms/{room_id}/close", token=tok_owner)
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(closed.json()["data"]["room"]["status"], "closed")
        self.assertEqual(
            self._req("POST", f"/api/rooms/{room_id}/messages", token=tok_m1, json={"content": "hello"}).status_code,
            400,
        )

    def test_in_app_room_invites_for_human_and_demo_players(self):
        tok_a, _ = self._register("inviter_human_1")
        tok_b, user_b = self._register("invitee_human_2")
        tok_c, user_c = self._register("invitee_human_3")
        _, demo_builder = self._login("demo_builder")

        created = self._req(
            "POST",
            "/api/rooms",
            token=tok_a,
            json={"title": "站内邀人测试房", "max_members": 4},
        )
        room_id = created.json()["data"]["room"]["id"]

        # Invite demo bot -> auto accepted immediately
        demo_inv = self._req(
            "POST",
            f"/api/rooms/{room_id}/invite",
            token=tok_a,
            json={"invitee_id": demo_builder["id"]},
        )
        self.assertEqual(demo_inv.status_code, 200, demo_inv.text)
        self.assertTrue(demo_inv.json()["data"]["auto_accepted"])
        self.assertIn(demo_builder["id"], [m["user_id"] for m in demo_inv.json()["data"]["snapshot"]["members"]])

        # Invite human player B by username -> pending invite in B's inbox
        hum_inv = self._req(
            "POST",
            f"/api/rooms/{room_id}/invite",
            token=tok_a,
            json={"account": "invitee_human_2", "message": "缺一快来"},
        )
        self.assertEqual(hum_inv.status_code, 200, hum_inv.text)
        self.assertFalse(hum_inv.json()["data"]["auto_accepted"])
        invite_id = hum_inv.json()["data"]["invite"]["id"]

        inbox_b = self._req("GET", "/api/invites?status=pending", token=tok_b)
        self.assertEqual(inbox_b.status_code, 200, inbox_b.text)
        self.assertEqual(inbox_b.json()["data"]["pending_count"], 1)
        self.assertEqual(inbox_b.json()["data"]["items"][0]["id"], invite_id)

        # User C cannot respond to B's invite
        self.assertEqual(
            self._req("POST", f"/api/invites/{invite_id}/respond", token=tok_c, json={"accept": True}).status_code,
            403,
        )

        # User B accepts -> joins room immediately
        acc = self._req("POST", f"/api/invites/{invite_id}/respond", token=tok_b, json={"accept": True})
        self.assertEqual(acc.status_code, 200, acc.text)
        self.assertTrue(acc.json()["data"]["accepted"])
        self.assertIn(user_b["id"], [m["user_id"] for m in acc.json()["data"]["snapshot"]["members"]])
        self.assertEqual(self._req("GET", "/api/invites?status=pending", token=tok_b).json()["data"]["pending_count"], 0)

        # Invite C then C declines
        inv_c = self._req("POST", f"/api/rooms/{room_id}/invite", token=tok_b, json={"invitee_id": user_c["id"]})
        self.assertEqual(inv_c.status_code, 200, inv_c.text)
        dec = self._req(
            "POST", f"/api/invites/{inv_c.json()['data']['invite']['id']}/respond", token=tok_c, json={"accept": False}
        )
        self.assertEqual(dec.status_code, 200, dec.text)
        self.assertFalse(dec.json()["data"]["accepted"])
        self.assertEqual(dec.json()["data"]["invite"]["status"], "declined")

    def test_room_realtime_sse_and_websocket_push(self):
        from fastapi.testclient import TestClient
        from routers.rooms import room_events_sse

        tok_a, _ = self._register("rt_user_a")
        tok_b, _ = self._register("rt_user_b")
        created = self._req("POST", "/api/rooms", token=tok_a, json={"title": "实时推送测试房", "max_members": 3})
        room_id = created.json()["data"]["room"]["id"]
        self._req("POST", f"/api/rooms/{room_id}/join", token=tok_b)

        # Invalid token rejected on SSE endpoint
        bad_sse = self._req("GET", f"/api/rooms/{room_id}/events?token=invalid-jwt")
        self.assertEqual(bad_sse.status_code, 401)

        # 1. Verify HTTP SSE push directly via StreamingResponse body_iterator + ASGITransport POST
        async def _verify_sse():
            resp = await room_events_sse(room_id=room_id, token=tok_a)
            self.assertEqual(resp.media_type, "text/event-stream")
            it = resp.body_iterator
            try:
                hello_chunk = await asyncio.wait_for(anext(it), timeout=3.0)
                self.assertIn("event: connected", hello_chunk)

                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    post_res = await client.post(
                        f"/api/rooms/{room_id}/messages",
                        headers={"Authorization": f"Bearer {tok_b}"},
                        json={"content": "SSE 实时消息测试"},
                    )
                    self.assertEqual(post_res.status_code, 200)

                update_chunk = await asyncio.wait_for(anext(it), timeout=3.0)
                self.assertIn("event: room_updated", update_chunk)
                self.assertIn("message_posted", update_chunk)
            finally:
                await it.aclose()

        asyncio.run(_verify_sse())

        # 2. Verify WebSocket hub endpoint via TestClient
        with TestClient(app) as client:
            with client.websocket_connect(f"/api/rooms/{room_id}/ws?token={tok_a}") as ws:
                hello = ws.receive_json()
                self.assertEqual(hello["type"], "connected")
                self.assertEqual(hello["room_id"], room_id)
                ws.send_text("ping")
                pong = ws.receive_json()
                self.assertEqual(pong["type"], "pong")
                post = client.post(
                    f"/api/rooms/{room_id}/messages",
                    headers={"Authorization": f"Bearer {tok_b}"},
                    json={"content": "WS 实时推送测试"},
                )
                self.assertEqual(post.status_code, 200)
                pushed = ws.receive_json()
                self.assertEqual(pushed["type"], "room_updated")
                self.assertEqual(pushed["event"], "message_posted")


if __name__ == "__main__":
    unittest.main()
