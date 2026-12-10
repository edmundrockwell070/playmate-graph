"""Tests for user registration, SteamID 1-to-1 binding, login, and game-state persistence."""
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
import security
from app import app


class AuthSystemTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._prev_db = os.environ.get("PLAYMATE_DB_PATH")
        self._prev_secret = os.environ.get("PLAYMATE_JWT_SECRET")
        os.environ["PLAYMATE_DB_PATH"] = str(Path(self._tmpdir.name) / "test_app.db")
        os.environ["PLAYMATE_JWT_SECRET"] = "test-secret-for-playmate-auth-suite"
        db.reset_db_cache()

    def tearDown(self):
        db.reset_db_cache()
        if self._prev_db is None:
            os.environ.pop("PLAYMATE_DB_PATH", None)
        else:
            os.environ["PLAYMATE_DB_PATH"] = self._prev_db
        if self._prev_secret is None:
            os.environ.pop("PLAYMATE_JWT_SECRET", None)
        else:
            os.environ["PLAYMATE_JWT_SECRET"] = self._prev_secret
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

    def test_seeded_demo_account_login_and_me(self):
        res = self._req("POST", "/api/auth/login", json={"account": "demo_coop", "password": "playmate123"})
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()["data"]
        self.assertTrue(data["token"])
        user = data["user"]
        self.assertEqual(user["username"], "demo_coop")
        self.assertTrue(user["is_demo"])
        self.assertGreater(user["game_counts"]["owned"], 0)
        self.assertGreater(len(user["preferences"]["liked_tags"]), 0)

        me = self._req("GET", "/api/me", token=data["token"])
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["data"]["id"], user["id"])

    @patch("steam_library._api_key", return_value="test-key")
    @patch("steam_library._request")
    def test_register_with_steamid_syncs_and_allows_steam_login(self, mock_req, _mock_key):
        steam_id = "76561198000000101"
        mock_req.return_value = {
            "game_count": 2,
            "games": [
                {"appid": 730, "playtime_forever": 600},
                {"appid": 413150, "playtime_forever": 180},
            ],
        }
        reg = self._req(
            "POST",
            "/api/auth/register",
            json={"account": steam_id, "password": "password123", "nickname": "大壮"},
        )
        self.assertEqual(reg.status_code, 200, reg.text)
        payload = reg.json()["data"]
        self.assertEqual(payload["user"]["username"], steam_id)
        self.assertEqual(payload["user"]["steam_id"], steam_id)
        self.assertEqual(payload["user"]["nickname"], "大壮")
        self.assertTrue(payload["steam_sync"]["ok"])
        self.assertEqual(payload["steam_sync"]["imported"], 2)
        self.assertEqual(payload["user"]["game_counts"]["owned"], 2)

        # Login with raw SteamID64
        login1 = self._req("POST", "/api/auth/login", json={"account": steam_id, "password": "password123"})
        self.assertEqual(login1.status_code, 200)

        # Login with Steam profiles URL also resolves to same SteamID
        login2 = self._req(
            "POST",
            "/api/auth/login",
            json={"account": f"https://steamcommunity.com/profiles/{steam_id}/", "password": "password123"},
        )
        self.assertEqual(login2.status_code, 200)
        self.assertEqual(login2.json()["data"]["user"]["id"], payload["user"]["id"])

        # Duplicate SteamID registration is rejected
        dup = self._req(
            "POST",
            "/api/auth/register",
            json={"account": "another_user", "password": "password123", "steam_account": steam_id},
        )
        self.assertEqual(dup.status_code, 409)

    @patch("steam_library.read_library")
    def test_register_with_steamid_handles_private_library_gracefully(self, mock_read):
        import steam_library

        mock_read.side_effect = steam_library.SteamLibraryError(404, "游戏库未公开")
        steam_id = "76561198000000202"
        reg = self._req(
            "POST",
            "/api/auth/register",
            json={"account": f"https://steamcommunity.com/profiles/{steam_id}", "password": "password123"},
        )
        self.assertEqual(reg.status_code, 200, reg.text)
        data = reg.json()["data"]
        self.assertEqual(data["user"]["steam_id"], steam_id)
        self.assertFalse(data["steam_sync"]["ok"])
        self.assertEqual(data["user"]["game_counts"]["owned"], 0)

    @patch("steam_library._api_key", return_value="test-key")
    @patch("steam_library._request")
    def test_register_with_vanity_url_and_1to1_bind_constraints(self, mock_req, _mock_key):
        vanity_steam_id = "76561198000000303"

        def fake_steam(method, _key, **params):
            if method == "ISteamUser/ResolveVanityURL":
                return {"success": 1, "steamid": vanity_steam_id}
            return {"game_count": 1, "games": [{"appid": 252490, "playtime_forever": 900}]}

        mock_req.side_effect = fake_steam
        reg_vanity = self._req(
            "POST",
            "/api/auth/register",
            json={"account": "https://steamcommunity.com/id/myvanity", "password": "password123"},
        )
        self.assertEqual(reg_vanity.status_code, 200, reg_vanity.text)
        self.assertEqual(reg_vanity.json()["data"]["user"]["steam_id"], vanity_steam_id)

        # Register normal username account, clone demo, then bind another SteamID
        reg_user = self._req(
            "POST",
            "/api/auth/register",
            json={"account": "alice_coop", "password": "password123"},
        )
        self.assertEqual(reg_user.status_code, 200, reg_user.text)
        token = reg_user.json()["data"]["token"]

        # Binding an already-taken SteamID must fail with 409
        conflict = self._req("POST", "/api/me/bind-steam", token=token, json={"account": vanity_steam_id})
        self.assertEqual(conflict.status_code, 409)

        # Bind a fresh SteamID successfully
        fresh_id = "76561198000000404"
        bind_ok = self._req("POST", "/api/me/bind-steam", token=token, json={"account": fresh_id})
        self.assertEqual(bind_ok.status_code, 200, bind_ok.text)
        self.assertEqual(bind_ok.json()["data"]["user"]["steam_id"], fresh_id)

        # Login with username OR bound SteamID both work
        login_by_steam = self._req("POST", "/api/auth/login", json={"account": fresh_id, "password": "password123"})
        self.assertEqual(login_by_steam.status_code, 200)
        self.assertEqual(login_by_steam.json()["data"]["user"]["username"], "alice_coop")

        # Attempting to bind a different SteamID to the same account fails 409 (1-to-1 rule)
        rebind = self._req("POST", "/api/me/bind-steam", token=token, json={"account": "76561198000000505"})
        self.assertEqual(rebind.status_code, 409)

    def test_preferences_clone_demo_and_game_states(self):
        reg = self._req("POST", "/api/auth/register", json={"account": "bob_tester", "password": "password123"})
        self.assertEqual(reg.status_code, 200)
        token = reg.json()["data"]["token"]

        # Clone demo profile
        cloned = self._req("POST", "/api/me/clone-demo", token=token, json={"synthetic_uid": "synthetic-u00007"})
        self.assertEqual(cloned.status_code, 200, cloned.text)
        self.assertGreater(cloned.json()["data"]["imported"], 0)

        # Update profile and preferences
        prof = self._req(
            "PUT",
            "/api/me/profile",
            token=token,
            json={"nickname": "Bob哥", "active_slot": "weekend", "bio": "周末联机"},
        )
        self.assertEqual(prof.status_code, 200)
        self.assertEqual(prof.json()["data"]["nickname"], "Bob哥")
        self.assertEqual(prof.json()["data"]["active_slot"], "weekend")

        pref = self._req(
            "PUT",
            "/api/me/preferences",
            token=token,
            json={"liked_tags": ["Co-op", "Survival"], "budget_usd": 15.0, "avoid_aspects": ["performance"]},
        )
        self.assertEqual(pref.status_code, 200)
        self.assertEqual(pref.json()["data"]["preferences"]["budget_usd"], 15.0)
        self.assertEqual(pref.json()["data"]["preferences"]["avoid_aspects"], ["performance"])

        # Clear budget explicitly
        pref_clear = self._req("PUT", "/api/me/preferences", token=token, json={"budget_usd": None})
        self.assertEqual(pref_clear.status_code, 200)
        self.assertIsNone(pref_clear.json()["data"]["preferences"]["budget_usd"])

        # Game state CRUD
        put_wish = self._req(
            "PUT",
            "/api/me/game-states/413150",
            token=token,
            json={"status": "wishlist"},
        )
        self.assertEqual(put_wish.status_code, 200)

        listed = self._req("GET", "/api/me/game-states?status=wishlist", token=token)
        self.assertEqual(listed.status_code, 200)
        self.assertEqual([x["appid"] for x in listed.json()["data"]["items"]], ["413150"])

        removed = self._req("DELETE", "/api/me/game-states/413150", token=token)
        self.assertEqual(removed.status_code, 200)
        self.assertTrue(removed.json()["data"]["removed"])

    def test_token_validation_and_rejection(self):
        no_auth = self._req("GET", "/api/me")
        self.assertEqual(no_auth.status_code, 401)

        bad_auth = self._req("GET", "/api/me", token="invalid.jwt.token")
        self.assertEqual(bad_auth.status_code, 401)

        expired = security.create_access_token(1, "demo_coop", ttl_seconds=-10)
        exp_res = self._req("GET", "/api/me", token=expired)
        self.assertEqual(exp_res.status_code, 401)

    def test_change_password_and_demo_account_protection(self):
        demo = self._req("POST", "/api/auth/login", json={"account": "demo_coop", "password": "playmate123"})
        demo_tok = demo.json()["data"]["token"]
        demo_ch = self._req(
            "POST",
            "/api/me/password",
            token=demo_tok,
            json={"current_password": "playmate123", "new_password": "newpass123"},
        )
        self.assertEqual(demo_ch.status_code, 400)

        reg = self._req("POST", "/api/auth/register", json={"account": "pwd_user", "password": "oldpass123"})
        self.assertEqual(reg.status_code, 200, reg.text)
        tok = reg.json()["data"]["token"]

        wrong = self._req(
            "POST",
            "/api/me/password",
            token=tok,
            json={"current_password": "wrongpass", "new_password": "newpass456"},
        )
        self.assertEqual(wrong.status_code, 400)

        same = self._req(
            "POST",
            "/api/me/password",
            token=tok,
            json={"current_password": "oldpass123", "new_password": "oldpass123"},
        )
        self.assertEqual(same.status_code, 400)

        ok = self._req(
            "POST",
            "/api/me/password",
            token=tok,
            json={"current_password": "oldpass123", "new_password": "newpass456"},
        )
        self.assertEqual(ok.status_code, 200, ok.text)

        old_login = self._req("POST", "/api/auth/login", json={"account": "pwd_user", "password": "oldpass123"})
        self.assertEqual(old_login.status_code, 401)

        new_login = self._req("POST", "/api/auth/login", json={"account": "pwd_user", "password": "newpass456"})
        self.assertEqual(new_login.status_code, 200)

    @patch("steam_library._api_key", return_value="test-key")
    @patch("steam_library._request")
    def test_rebind_and_unbind_steam_preserves_manual_and_replaces_steam_library(self, mock_req, _mock_key):
        steam_1 = "76561198000000701"
        steam_2 = "76561198000000702"
        steam_taken = "76561198000000703"

        def fake_steam(_method, _key, steamid=None, **_kwargs):
            if steamid == steam_1:
                return {"game_count": 2, "games": [{"appid": 730, "playtime_forever": 100}, {"appid": 413150, "playtime_forever": 200}]}
            if steamid == steam_2:
                return {"game_count": 1, "games": [{"appid": 252490, "playtime_forever": 300}]}
            return {"game_count": 0, "games": []}

        mock_req.side_effect = fake_steam

        reg_a = self._req(
            "POST",
            "/api/auth/register",
            json={"account": "rebind_a", "password": "password123", "steam_account": steam_1},
        )
        self.assertEqual(reg_a.status_code, 200, reg_a.text)
        tok_a = reg_a.json()["data"]["token"]

        reg_b = self._req(
            "POST",
            "/api/auth/register",
            json={"account": "rebind_b", "password": "password123", "steam_account": steam_taken},
        )
        self.assertEqual(reg_b.status_code, 200, reg_b.text)
        tok_b = reg_b.json()["data"]["token"]

        # Add manual wishlist entry (should survive Steam rebind & unbind)
        self._req("PUT", "/api/me/game-states/570", token=tok_a, json={"status": "wishlist"})

        # Rebinding to a SteamID owned by user B fails with 409
        conflict = self._req("POST", "/api/me/rebind-steam", token=tok_a, json={"account": steam_taken})
        self.assertEqual(conflict.status_code, 409)

        # Rebind user A to steam_2 and replace old Steam library
        rebound = self._req(
            "POST",
            "/api/me/rebind-steam",
            token=tok_a,
            json={"account": steam_2, "replace_steam_library": True},
        )
        self.assertEqual(rebound.status_code, 200, rebound.text)
        rdata = rebound.json()["data"]
        self.assertEqual(rdata["user"]["steam_id"], steam_2)
        self.assertEqual(rdata["previous_steam_id"], steam_1)
        owned_a = [x["appid"] for x in self._req("GET", "/api/me/game-states?status=owned", token=tok_a).json()["data"]["items"]]
        self.assertEqual(owned_a, ["252490"])
        wish_a = [x["appid"] for x in self._req("GET", "/api/me/game-states?status=wishlist", token=tok_a).json()["data"]["items"]]
        self.assertEqual(wish_a, ["570"])

        # Freed steam_1 can now be rebound by user B
        rebound_b = self._req("POST", "/api/me/rebind-steam", token=tok_b, json={"account": steam_1})
        self.assertEqual(rebound_b.status_code, 200, rebound_b.text)
        self.assertEqual(rebound_b.json()["data"]["user"]["steam_id"], steam_1)

        # Unbind steam_2 from user A
        unbound = self._req("DELETE", "/api/me/steam?clear_steam_library=true", token=tok_a)
        self.assertEqual(unbound.status_code, 200, unbound.text)
        self.assertIsNone(unbound.json()["data"]["user"]["steam_id"])
        self.assertEqual(unbound.json()["data"]["unbound_steam_id"], steam_2)
        self.assertEqual(
            self._req("GET", "/api/me/game-states?status=owned", token=tok_a).json()["data"]["items"],
            [],
        )
        self.assertEqual(
            [x["appid"] for x in self._req("GET", "/api/me/game-states?status=wishlist", token=tok_a).json()["data"]["items"]],
            ["570"],
        )
        # Unbinding again when not bound returns 400
        self.assertEqual(self._req("DELETE", "/api/me/steam", token=tok_a).status_code, 400)


if __name__ == "__main__":
    unittest.main()
