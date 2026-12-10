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
from routers import social


class SocialTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._prev_db = os.environ.get("PLAYMATE_DB_PATH")
        os.environ["PLAYMATE_DB_PATH"] = str(Path(self._tmpdir.name) / "social.db")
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

    def tearDown(self):
        db.reset_db_cache()
        if self._prev_db is None:
            os.environ.pop("PLAYMATE_DB_PATH", None)
        else:
            os.environ["PLAYMATE_DB_PATH"] = self._prev_db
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


if __name__ == "__main__":
    unittest.main()
