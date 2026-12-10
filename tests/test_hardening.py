"""Tests for engineering hardening: security headers, CORS, payload limit, rate limiting, and login guard."""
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
import rate_limit
from app import app


class EngineeringHardeningTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._env_backup = {
            k: os.environ.get(k)
            for k in (
                "PLAYMATE_DB_PATH",
                "PLAYMATE_JWT_SECRET",
                "PLAYMATE_LIMIT_AI",
                "PLAYMATE_LOGIN_MAX_FAILURES",
                "PLAYMATE_LOGIN_COOLDOWN_SEC",
                "LLM_API_KEY",
                "LLM_MAX_TOKENS",
                "LLM_DAILY_USER_LIMIT",
                "LLM_DAILY_GLOBAL_LIMIT",
                "LLM_ALLOW_GUEST",
            )
        }
        os.environ["PLAYMATE_DB_PATH"] = str(Path(self._tmpdir.name) / "test_hardening.db")
        os.environ["PLAYMATE_JWT_SECRET"] = "test-secret-hardening"
        os.environ["LLM_API_KEY"] = ""
        self._env_patcher = patch("ai.config._read_env_files", return_value={})
        self._env_patcher.start()
        db.reset_db_cache()
        rate_limit.reset_all_limiters()

    def tearDown(self):
        rate_limit.reset_all_limiters()
        self._env_patcher.stop()
        db.reset_db_cache()
        for k, prev in self._env_backup.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev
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

    def test_security_headers_and_cors_allowlist(self):
        res = self._req("GET", "/api/health", headers={"Origin": "http://127.0.0.1:8010"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(res.headers.get("x-frame-options"), "SAMEORIGIN")
        self.assertEqual(res.headers.get("referrer-policy"), "strict-origin-when-cross-origin")
        self.assertIn("camera=()", res.headers.get("permissions-policy", ""))
        self.assertEqual(res.headers.get("access-control-allow-origin"), "http://127.0.0.1:8010")
        self.assertTrue(res.json()["meta"]["rate_limit_enabled"])

        # Untrusted external origin is not allowed by default
        bad_origin = self._req("GET", "/api/health", headers={"Origin": "https://evil.example"})
        self.assertEqual(bad_origin.status_code, 200)
        self.assertIsNone(bad_origin.headers.get("access-control-allow-origin"))

    def test_oversized_payload_rejected_with_413(self):
        huge = "x" * (1_100_000)
        res = self._req("POST", "/api/auth/login", content=huge, headers={"Content-Type": "application/json"})
        self.assertEqual(res.status_code, 413)
        self.assertFalse(res.json()["ok"])

    def test_ai_rate_limit_enforces_429_per_user(self):
        os.environ["PLAYMATE_LIMIT_AI"] = "2/60"
        tok_a = self._req(
            "POST", "/api/auth/register", json={"account": "rl_user_a", "password": "password123"}
        ).json()["data"]["token"]
        tok_b = self._req(
            "POST", "/api/auth/register", json={"account": "rl_user_b", "password": "password123"}
        ).json()["data"]["token"]

        for _ in range(2):
            ok = self._req("POST", "/api/ai/chat", token=tok_a, json={"message": "CS2怎么样", "mode": "local"})
            self.assertEqual(ok.status_code, 200, ok.text)

        blocked = self._req("POST", "/api/ai/chat", token=tok_a, json={"message": "再来一次", "mode": "local"})
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked.headers)

        # User B still has independent quota
        ok_b = self._req("POST", "/api/ai/chat", token=tok_b, json={"message": "CS2怎么样", "mode": "local"})
        self.assertEqual(ok_b.status_code, 200, ok_b.text)

    def test_login_brute_force_guard_locks_and_resets(self):
        os.environ["PLAYMATE_LOGIN_MAX_FAILURES"] = "3"
        os.environ["PLAYMATE_LOGIN_COOLDOWN_SEC"] = "30"
        self._req("POST", "/api/auth/register", json={"account": "victim_u", "password": "secret123"})

        for _ in range(3):
            bad = self._req("POST", "/api/auth/login", json={"account": "victim_u", "password": "wrong"})
            self.assertEqual(bad.status_code, 401)

        locked = self._req("POST", "/api/auth/login", json={"account": "victim_u", "password": "secret123"})
        self.assertEqual(locked.status_code, 429)
        self.assertIn("Retry-After", locked.headers)

        # Other account is not locked out
        other = self._req("POST", "/api/auth/login", json={"account": "demo_coop", "password": "playmate123"})
        self.assertEqual(other.status_code, 200)

    @patch("ai.agent._call_chat_completion")
    def test_guest_forced_local_and_daily_llm_quota_circuit_breaker(self, mock_llm):
        os.environ["LLM_API_KEY"] = "sk-test-quota"
        os.environ["LLM_MAX_TOKENS"] = "888"
        os.environ["LLM_DAILY_USER_LIMIT"] = "2"
        os.environ["LLM_DAILY_GLOBAL_LIMIT"] = "3"
        os.environ["LLM_ALLOW_GUEST"] = "0"

        def fake_llm(cfg, messages, *, tools=None, stream=False):
            self.assertEqual(cfg.max_tokens, 888)
            return {"choices": [{"message": {"role": "assistant", "content": "大模型推荐《Stardew Valley》。"}}]}

        mock_llm.side_effect = fake_llm

        # 1. Guest call cannot consume external LLM and downgrades cleanly to local RAG
        guest_res = self._req("POST", "/api/ai/chat", json={"message": "CS2怎么样", "mode": "auto"})
        self.assertEqual(guest_res.status_code, 200, guest_res.text)
        gdata = guest_res.json()["data"]
        self.assertEqual(gdata["mode"], "local_fallback")
        self.assertIn("游客", gdata["quota_notice"] or "")
        self.assertEqual(mock_llm.call_count, 0)

        tok_a = self._req(
            "POST", "/api/auth/register", json={"account": "q_user_a", "password": "password123"}
        ).json()["data"]["token"]
        tok_b = self._req(
            "POST", "/api/auth/register", json={"account": "q_user_b", "password": "password123"}
        ).json()["data"]["token"]

        # 2. User A uses 2/2 daily LLM quota -> 3rd call hits per-user cap and auto-downgrades
        for _ in range(2):
            r = self._req("POST", "/api/ai/chat", token=tok_a, json={"message": "推荐联机游戏"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["data"]["mode"], "llm")
        self.assertEqual(mock_llm.call_count, 2)

        r_over_user = self._req("POST", "/api/ai/chat", token=tok_a, json={"message": "再来一条"})
        self.assertEqual(r_over_user.status_code, 200)
        self.assertEqual(r_over_user.json()["data"]["mode"], "local_fallback")
        self.assertIn("2 次/天", r_over_user.json()["data"]["quota_notice"] or "")
        self.assertEqual(mock_llm.call_count, 2)

        # 3. User B uses global slot #3 -> next call hits global daily cap (3/3) and auto-downgrades
        r_b1 = self._req("POST", "/api/ai/chat", token=tok_b, json={"message": "推荐联机游戏"})
        self.assertEqual(r_b1.status_code, 200)
        self.assertEqual(r_b1.json()["data"]["mode"], "llm")
        self.assertEqual(mock_llm.call_count, 3)

        r_over_global = self._req("POST", "/api/ai/chat", token=tok_b, json={"message": "再问一条"})
        self.assertEqual(r_over_global.status_code, 200)
        self.assertEqual(r_over_global.json()["data"]["mode"], "local_fallback")
        self.assertIn("全站", r_over_global.json()["data"]["quota_notice"] or "")
        self.assertEqual(mock_llm.call_count, 3)

        # 4. /api/ai/config reports daily usage and limits
        cfg_res = self._req("GET", "/api/ai/config", token=tok_a)
        self.assertEqual(cfg_res.status_code, 200)
        limits = cfg_res.json()["data"]["limits"]
        self.assertEqual(limits["max_tokens"], 888)
        self.assertEqual(limits["user_used_today"], 2)
        self.assertEqual(limits["global_used_today"], 3)


if __name__ == "__main__":
    unittest.main()
