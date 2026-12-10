"""Tests for community feed, posts, likes, comments, reporting, and admin moderation."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

os.environ["DATA_MODE"] = "local"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import db
import models
from routers import community


class _DummyService:
    games = {
        "730": {"name": "Counter-Strike 2", "tags_list": ["FPS", "Tactical", "动作"]},
        "413150": {"name": "Stardew Valley", "tags_list": ["Farming", "Co-op", "种田"]},
    }


class CommunityTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._prev_db = os.environ.get("PLAYMATE_DB_PATH")
        self._prev_admins = os.environ.get("PLAYMATE_ADMIN_USERNAMES")
        os.environ["PLAYMATE_DB_PATH"] = str(Path(self._tmpdir.name) / "community.db")
        os.environ["PLAYMATE_ADMIN_USERNAMES"] = "mod_admin"
        db.reset_db_cache()
        db.ensure_db_ready(seed_demo=False)

        with db.get_conn() as conn:
            self.alice = dict(
                models.create_user(conn, username="alice_c", password_hash="x", nickname="Alice")
            )
            self.bob = dict(
                models.create_user(conn, username="bob_c", password_hash="x", nickname="Bob")
            )
            self.admin = dict(
                models.create_user(conn, username="mod_admin", password_hash="x", nickname="Admin")
            )
            models.update_user_preferences(
                conn, self.alice["id"], liked_tags=["Co-op", "动作"], budget_usd=None, avoid_aspects=[]
            )

        self._svc_patcher = patch("service.get_service", return_value=_DummyService())
        self._svc_patcher.start()

    def tearDown(self):
        self._svc_patcher.stop()
        db.reset_db_cache()
        if self._prev_db is None:
            os.environ.pop("PLAYMATE_DB_PATH", None)
        else:
            os.environ["PLAYMATE_DB_PATH"] = self._prev_db
        if self._prev_admins is None:
            os.environ.pop("PLAYMATE_ADMIN_USERNAMES", None)
        else:
            os.environ["PLAYMATE_ADMIN_USERNAMES"] = self._prev_admins
        self._tmpdir.cleanup()

    def test_post_feed_ranking_likes_comments_and_delete(self):
        p1 = community.create_post(
            community.PostRequest(title="CS2 交流", body="这款动作射击游戏很耐玩", tags=["FPS"], game_appid="730"),
            user=self.bob,
        )
        p2 = community.create_post(
            community.PostRequest(title="星露谷", body="周末一起种田", tags=["Co-op"], game_appid="413150"),
            user=self.bob,
        )

        # CJK keyword in body should match Alice's liked tag "动作" even without exact tag
        p_cjk = community.create_post(
            community.PostRequest(title="无标签测试", body="这款动作游戏手感很好", tags=[]),
            user=self.bob,
        )
        p_plain = community.create_post(
            community.PostRequest(title="纯日常", body="今天天气不错", tags=[]),
            user=self.bob,
        )
        cjk_feed = community.community_feed(sort="recommended", limit=20, offset=0, user=self.alice)
        scores = {item["id"]: item["recommendation_score"] for item in cjk_feed["items"]}
        self.assertGreater(scores[p_cjk["post_id"]], scores[p_plain["post_id"]])
        community.delete_post(p_cjk["post_id"], user=self.bob)
        community.delete_post(p_plain["post_id"], user=self.bob)

        # Feature p1 so it outranks p2 on recommended feed
        admin_user = community._require_admin(self.admin)
        community.admin_feature_post(
            p1["post_id"], community.FeaturePostRequest(enabled=True, hours=12, weight=30), admin=admin_user
        )
        feed = community.community_feed(sort="recommended", limit=20, offset=0, user=self.alice)
        self.assertEqual(feed["total"], 2)
        self.assertEqual(feed["items"][0]["id"], p1["post_id"])
        self.assertTrue(feed["items"][0]["is_featured"])

        # Like and comment
        liked = community.toggle_like(p2["post_id"], user=self.alice)
        self.assertTrue(liked["liked"])
        self.assertEqual(liked["like_count"], 1)

        comment = community.create_comment(p2["post_id"], community.CommentRequest(body="加我一个"), user=self.alice)
        self.assertTrue(comment["ok"])
        comments = community.list_comments(p2["post_id"], limit=50)
        self.assertEqual(len(comments["items"]), 1)
        self.assertEqual(comments["items"][0]["body"], "加我一个")

        # Non-author cannot delete
        with self.assertRaises(HTTPException) as ctx:
            community.delete_post(p2["post_id"], user=self.alice)
        self.assertEqual(ctx.exception.status_code, 403)

    def test_moderation_hides_post_and_blocks_likes_and_comments(self):
        created = community.create_post(
            community.PostRequest(title="违规广告", body="加群领福利 100%"),
            user=self.bob,
        )
        post_id = created["post_id"]
        community.create_comment(post_id, community.CommentRequest(body="前排"), user=self.alice)

        # Cannot report own post
        with self.assertRaises(HTTPException) as own_err:
            community.report_post(
                post_id, community.ReportRequest(reason="spam", details="self"), user=self.bob
            )
        self.assertEqual(own_err.exception.status_code, 400)

        rep = community.report_post(
            post_id, community.ReportRequest(reason="spam", details="广告贴"), user=self.alice
        )
        self.assertEqual(rep["status"], "pending")

        # Duplicate pending report rejected
        with self.assertRaises(HTTPException) as dup_err:
            community.report_post(
                post_id, community.ReportRequest(reason="spam", details="again"), user=self.alice
            )
        self.assertEqual(dup_err.exception.status_code, 409)

        # Non-admin denied
        with self.assertRaises(HTTPException) as auth_err:
            community._require_admin(self.alice)
        self.assertEqual(auth_err.exception.status_code, 403)

        # Admin hides post via report resolution
        admin_user = community._require_admin(self.admin)
        resolved = community.admin_resolve_report(
            rep["report_id"], community.ResolveReportRequest(action="hide", note="确认为广告"), admin=admin_user
        )
        self.assertEqual(resolved["status"], "resolved")
        self.assertEqual(resolved["post_status"], "hidden")

        # Hidden post is absent from feed and blocked from likes/comments/listing comments
        feed = community.community_feed(sort="latest", limit=20, offset=0, user=self.alice)
        self.assertEqual(feed["total"], 0)

        for fn in (
            lambda: community.toggle_like(post_id, user=self.alice),
            lambda: community.list_comments(post_id, limit=50),
            lambda: community.create_comment(post_id, community.CommentRequest(body="还能发吗"), user=self.alice),
        ):
            with self.assertRaises(HTTPException) as hidden_err:
                fn()
            self.assertEqual(hidden_err.exception.status_code, 404)

        # Admin search escapes % literally
        matched_pct = community.admin_list_posts(status="all", q="%", limit=50, offset=0, _admin=admin_user)
        self.assertEqual(matched_pct["total"], 1)
        unmatched_pct = community.admin_list_posts(status="all", q="100%不存在", limit=50, offset=0, _admin=admin_user)
        self.assertEqual(unmatched_pct["total"], 0)


if __name__ == "__main__":
    unittest.main()
