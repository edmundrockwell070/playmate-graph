"""Tests for friend search, mutual-consent friend requests, and friend-only DMs."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException

os.environ["DATA_MODE"] = "local"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import db
import models
import security
from routers import community, social


class SocialTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._prev_db = os.environ.get("PLAYMATE_DB_PATH")
        self._prev_admins = os.environ.get("PLAYMATE_ADMIN_USERNAMES")
        os.environ["PLAYMATE_DB_PATH"] = str(Path(self._tmpdir.name) / "social.db")
        os.environ["PLAYMATE_ADMIN_USERNAMES"] = "soc_admin"
        db.reset_db_cache()
        db.ensure_db_ready(seed_demo=False)

        with db.get_conn() as conn:
            self.alice = dict(
                models.create_user(
                    conn,
                    username="alice_s",
                    password_hash="x",
                    nickname="AliceS",
                    steam_id="76561198000000111",
                )
            )
            self.bob = dict(
                models.create_user(
                    conn,
                    username="bob_s",
                    password_hash="x",
                    nickname="BobS",
                    steam_id="76561198000000222",
                )
            )
            self.demo = dict(
                models.create_user(
                    conn,
                    username="demo_hidden",
                    password_hash="x",
                    nickname="Demo",
                    is_demo=True,
                )
            )
            self.admin = dict(
                models.create_user(conn, username="soc_admin", password_hash="x", nickname="Admin")
            )

    def tearDown(self):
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

    def test_search_privacy_and_unicode_digit_safety(self):
        # Partial SteamID prefix does not enumerate non-friends
        prefix_res = social.search_users(q="76561198", current_user=self.alice)
        self.assertEqual(prefix_res["data"]["items"], [])

        # Exact SteamID64 finds Bob, while hiding Bob's steam_id until accepted as friend
        exact_res = social.search_users(q="76561198000000222", current_user=self.alice)
        self.assertEqual(len(exact_res["data"]["items"]), 1)
        self.assertEqual(exact_res["data"]["items"][0]["id"], self.bob["id"])
        self.assertIsNone(exact_res["data"]["items"][0]["steam_id"])

        # Non-ASCII digit like superscript '²' must not trigger ValueError (500)
        unicode_digit_res = social.search_users(q="²", current_user=self.alice)
        self.assertEqual(unicode_digit_res["data"]["items"], [])

        # Demo accounts are excluded
        demo_res = social.search_users(q="demo_hidden", current_user=self.alice)
        self.assertEqual(demo_res["data"]["items"], [])

    def test_friend_request_consent_and_direct_messages(self):
        # Cannot chat before friendship is accepted
        with self.assertRaises(HTTPException) as blocked_read:
            social.list_messages(self.bob["id"], after_id=0, limit=50, current_user=self.alice)
        self.assertEqual(blocked_read.exception.status_code, 403)

        with self.assertRaises(HTTPException) as blocked_send:
            social.send_message(
                self.bob["id"], social.MessageRequest(body="hi"), current_user=self.alice
            )
        self.assertEqual(blocked_send.exception.status_code, 403)

        # Alice requests Bob -> Bob declines -> Bob sends back -> Alice accepts
        req1 = social.send_friend_request(
            social.FriendRequestCreate(user_id=self.bob["id"]), current_user=self.alice
        )
        self.assertEqual(req1["data"]["relationship"], "outgoing")

        declined = social.respond_friend_request(
            self.alice["id"], social.FriendRequestResponse(action="decline"), current_user=self.bob
        )
        self.assertEqual(declined["data"]["relationship"], "declined")

        req2 = social.send_friend_request(
            social.FriendRequestCreate(user_id=self.alice["id"]), current_user=self.bob
        )
        self.assertEqual(req2["data"]["relationship"], "outgoing")

        accepted = social.respond_friend_request(
            self.bob["id"], social.FriendRequestResponse(action="accept"), current_user=self.alice
        )
        self.assertEqual(accepted["data"]["relationship"], "accepted")

        # Now search exposes friend's steam_id
        friend_search = social.search_users(q="bob_s", current_user=self.alice)
        self.assertEqual(friend_search["data"]["items"][0]["steam_id"], "76561198000000222")

        # Bob sends 2 messages -> Alice sees 2 unread -> Alice reads -> unread resets to 0
        m1 = social.send_message(
            self.alice["id"], social.MessageRequest(body="晚上开黑吗"), current_user=self.bob
        )
        m2 = social.send_message(
            self.alice["id"], social.MessageRequest(body="八点见"), current_user=self.bob
        )
        summary_before = social.social_summary(current_user=self.alice)
        self.assertEqual(summary_before["data"]["friends"][0]["unread_count"], 2)

        msgs = social.list_messages(self.bob["id"], after_id=0, limit=50, current_user=self.alice)
        self.assertEqual([m["body"] for m in msgs["data"]["items"]], ["晚上开黑吗", "八点见"])

        summary_after = social.social_summary(current_user=self.alice)
        self.assertEqual(summary_after["data"]["friends"][0]["unread_count"], 0)

        # Incremental poll after first message only returns second message
        inc = social.list_messages(
            self.bob["id"], after_id=m1["data"]["id"], limit=50, current_user=self.alice
        )
        self.assertEqual([m["id"] for m in inc["data"]["items"]], [m2["data"]["id"]])

    def test_dm_reporting_warning_ban_and_unban(self):
        # Make Alice and Bob friends first
        social.send_friend_request(
            social.FriendRequestCreate(user_id=self.bob["id"]), current_user=self.alice
        )
        social.respond_friend_request(
            self.alice["id"], social.FriendRequestResponse(action="accept"), current_user=self.bob
        )
        m1 = social.send_message(
            self.alice["id"], social.MessageRequest(body="垃圾广告链接"), current_user=self.bob
        )
        m2 = social.send_message(
            self.alice["id"], social.MessageRequest(body="辱骂消息"), current_user=self.bob
        )

        # Cannot report own message or someone else's unrelated message
        with self.assertRaises(HTTPException) as self_rep:
            social.report_message(
                m1["data"]["id"],
                social.MessageReportRequest(reason="spam"),
                current_user=self.bob,
            )
        self.assertEqual(self_rep.exception.status_code, 400)

        with self.assertRaises(HTTPException) as other_rep:
            social.report_message(
                m1["data"]["id"],
                social.MessageReportRequest(reason="spam"),
                current_user=self.admin,
            )
        self.assertEqual(other_rep.exception.status_code, 403)

        rep1 = social.report_message(
            m1["data"]["id"],
            social.MessageReportRequest(reason="spam", details="广告"),
            current_user=self.alice,
        )
        self.assertEqual(rep1["status"], "pending")

        # Duplicate pending report blocked
        with self.assertRaises(HTTPException) as dup:
            social.report_message(
                m1["data"]["id"],
                social.MessageReportRequest(reason="spam"),
                current_user=self.alice,
            )
        self.assertEqual(dup.exception.status_code, 409)

        admin_user = community._require_admin(self.admin)
        listed = social.admin_list_message_reports(status="pending", limit=50, offset=0, _admin=admin_user)
        self.assertEqual(listed["total"], 1)

        # Warn Bob
        warned = social.admin_resolve_message_report(
            rep1["report_id"],
            social.ResolveMessageReportRequest(action="warn", note="请文明交流"),
            admin=admin_user,
        )
        self.assertEqual(warned["status"], "resolved")
        with db.get_conn() as conn:
            bob_warned = models.get_user_by_id(conn, self.bob["id"], include_moderation=True)
        self.assertEqual(bob_warned["moderation"]["warning_count"], 1)

        # Report second message and ban Bob
        rep2 = social.report_message(
            m2["data"]["id"],
            social.MessageReportRequest(reason="harassment"),
            current_user=self.alice,
        )
        banned = social.admin_resolve_message_report(
            rep2["report_id"],
            social.ResolveMessageReportRequest(action="ban", note="多次违规", duration_hours=24),
            admin=admin_user,
        )
        self.assertTrue(banned["banned_until"])
        with db.get_conn() as conn:
            bob_banned = models.get_user_by_id(conn, self.bob["id"], include_moderation=True)
        with self.assertRaises(HTTPException) as ban_err:
            security.ensure_not_banned(bob_banned)
        self.assertEqual(ban_err.exception.status_code, 403)

        banned_list = social.admin_list_social_users(q="bob_s", status="banned", limit=50, _admin=admin_user)
        self.assertEqual(len(banned_list["items"]), 1)

        # Unban restores access
        unbanned = social.admin_unban_social_user(self.bob["id"], admin=admin_user)
        self.assertTrue(unbanned["ok"])
        with db.get_conn() as conn:
            bob_clean = models.get_user_by_id(conn, self.bob["id"], include_moderation=True)
        security.ensure_not_banned(bob_clean)


if __name__ == "__main__":
    unittest.main()
