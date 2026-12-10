"""Tests for LLM configuration, Tool Calling loop, RAG citations, SSE streaming, and local fallback."""
import asyncio
import json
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


class AssistantTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._prev_env = {
            k: os.environ.get(k)
            for k in (
                "PLAYMATE_DB_PATH",
                "PLAYMATE_JWT_SECRET",
                "LLM_API_KEY",
                "LLM_BASE_URL",
                "LLM_MODEL",
                "OPENAI_API_KEY",
                "DEEPSEEK_API_KEY",
                "DASHSCOPE_API_KEY",
            )
        }
        os.environ["PLAYMATE_DB_PATH"] = str(Path(self._tmpdir.name) / "test_ai.db")
        os.environ["PLAYMATE_JWT_SECRET"] = "test-secret-for-assistant"
        for key in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY"):
            os.environ[key] = ""
        self._env_patcher = patch("ai.config._read_env_files", return_value={})
        self._env_patcher.start()
        db.reset_db_cache()

    def tearDown(self):
        self._env_patcher.stop()
        db.reset_db_cache()
        for k, prev in self._prev_env.items():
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

    def test_ai_config_hides_secrets_and_reports_rag_status(self):
        cfg_off = self._req("GET", "/api/ai/config")
        self.assertEqual(cfg_off.status_code, 200)
        data = cfg_off.json()["data"]
        self.assertFalse(data["configured"])
        self.assertEqual(data["model"], "playmate-rag-local")
        self.assertTrue(data["rag"]["ready"])

        os.environ["LLM_API_KEY"] = "sk-secret-value-123"
        os.environ["LLM_BASE_URL"] = "https://api.deepseek.com/v1"
        os.environ["LLM_MODEL"] = "deepseek-chat"
        cfg_on = self._req("GET", "/api/ai/config")
        self.assertEqual(cfg_on.status_code, 200)
        on_data = cfg_on.json()["data"]
        self.assertTrue(on_data["configured"])
        self.assertEqual(on_data["provider"], "deepseek")
        self.assertEqual(on_data["model"], "deepseek-chat")
        self.assertNotIn("sk-secret-value-123", cfg_on.text)

    def test_local_fallback_single_game_comparison_and_room_draft(self):
        # Single-game review question -> retrieves real CS2 evidence
        res = self._req(
            "POST",
            "/api/ai/chat",
            json={"message": "CS2 的外挂和掉帧情况怎么样？", "stream": False},
        )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()["data"]
        self.assertEqual(data["mode"], "local_fallback")
        self.assertTrue(any(g["appid"] == "730" for g in data["cited_games"]))
        self.assertGreater(len(data["cited_reviews"]), 0)
        self.assertTrue(all(ev["appid"] == "730" for ev in data["cited_reviews"]))
        self.assertIn("[#", data["answer"])

        # Game comparison + room draft intent in follow-up within the same session
        res2 = self._req(
            "POST",
            "/api/ai/chat",
            json={
                "session_id": data["session_id"],
                "message": "对比一下星露谷物语和Rust，想找人双人建房一起玩，预算20美元以内",
                "stream": False,
            },
        )
        self.assertEqual(res2.status_code, 200, res2.text)
        d2 = res2.json()["data"]
        cited_ids = {g["appid"] for g in d2["cited_games"]}
        self.assertIn("413150", cited_ids)
        self.assertIn("252490", cited_ids)
        self.assertIsNotNone(d2["room_draft"])
        self.assertEqual(d2["room_draft"]["budget_usd"], 20.0)

        # History persistence check
        hist = self._req("GET", f"/api/ai/sessions/{data['session_id']}/messages")
        self.assertEqual(hist.status_code, 200)
        self.assertEqual(len(hist.json()["data"]["messages"]), 4)

    def test_authenticated_session_privacy_and_ignored_filter(self):
        login_a = self._req("POST", "/api/auth/login", json={"account": "demo_coop", "password": "playmate123"})
        token_a = login_a.json()["data"]["token"]

        reg_b = self._req("POST", "/api/auth/register", json={"account": "user_b_ai", "password": "password123"})
        token_b = reg_b.json()["data"]["token"]

        # Mark Stardew Valley (413150) as ignored for user A, then ask for farming coop recommendations
        self._req("PUT", "/api/me/game-states/413150", token=token_a, json={"status": "ignored"})
        chat_a = self._req(
            "POST",
            "/api/ai/chat",
            token=token_a,
            json={"message": "推荐一些双人联机种田游戏", "stream": False},
        )
        self.assertEqual(chat_a.status_code, 200)
        d_a = chat_a.json()["data"]
        self.assertNotIn("413150", [g["appid"] for g in d_a["cited_games"]])

        # Session privacy: user B cannot view or delete user A's session
        sid = d_a["session_id"]
        self.assertEqual(self._req("GET", f"/api/ai/sessions/{sid}/messages", token=token_b).status_code, 403)
        self.assertEqual(self._req("DELETE", f"/api/ai/sessions/{sid}", token=token_b).status_code, 404)

        # User A can list and delete own session
        sess_list = self._req("GET", "/api/ai/sessions", token=token_a)
        self.assertEqual(sess_list.status_code, 200)
        self.assertTrue(any(s["id"] == sid for s in sess_list.json()["data"]))
        self.assertEqual(self._req("DELETE", f"/api/ai/sessions/{sid}", token=token_a).status_code, 200)

    @patch("ai.agent._call_chat_completion")
    def test_llm_tool_calling_loop_and_sse_streaming(self, mock_llm):
        os.environ["LLM_API_KEY"] = "sk-mock-key"
        os.environ["LLM_BASE_URL"] = "https://api.deepseek.com/v1"
        os.environ["LLM_MODEL"] = "deepseek-chat"

        def fake_llm(cfg, messages, *, tools=None, stream=False):
            # Round 1: model decides to call get_game_review_evidence for Stardew Valley
            if tools and not any(m.get("role") == "tool" for m in messages):
                return {
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "get_game_review_evidence",
                                            "arguments": json.dumps(
                                                {"game_query": "星露谷物语", "concern": "联机 玩法", "topk": 2},
                                                ensure_ascii=False,
                                            ),
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                }
            # Final turn (streaming)
            if stream:
                return iter(["《星露谷物语》", "非常适合双人合作，", "节奏轻松耐玩。"])
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "《星露谷物语》非常适合双人合作，节奏轻松耐玩。",
                        }
                    }
                ]
            }

        mock_llm.side_effect = fake_llm

        login = self._req("POST", "/api/auth/login", json={"account": "demo_coop", "password": "playmate123"})
        self.assertEqual(login.status_code, 200)
        tok = login.json()["data"]["token"]

        # Test SSE stream response for authenticated user
        sse = self._req(
            "POST",
            "/api/ai/chat",
            token=tok,
            json={"message": "星露谷物语适合联机玩吗？", "stream": True},
        )
        self.assertEqual(sse.status_code, 200)
        body = sse.text
        self.assertIn("event: tool", body)
        self.assertIn("get_game_review_evidence", body)
        self.assertIn("event: delta", body)
        self.assertIn("《星露谷物语》", body)
        self.assertIn("event: citations", body)
        self.assertIn("413150", body)
        self.assertIn("event: done", body)


if __name__ == "__main__":
    unittest.main()
