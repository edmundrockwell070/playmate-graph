"""Tests for player app release metadata, admin publishing, and root service worker route."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException

os.environ["DATA_MODE"] = "local"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import app as backend_app
import db
import models
from routers import app_release, community


class AppReleaseTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._prev_db = os.environ.get("PLAYMATE_DB_PATH")
        self._prev_admins = os.environ.get("PLAYMATE_ADMIN_USERNAMES")
        os.environ["PLAYMATE_DB_PATH"] = str(Path(self._tmpdir.name) / "app_release.db")
        os.environ["PLAYMATE_ADMIN_USERNAMES"] = "rel_admin"
        db.reset_db_cache()
        db.ensure_db_ready(seed_demo=False)

        with db.get_conn() as conn:
            self.user = dict(
                models.create_user(conn, username="player_u", password_hash="x", nickname="Player")
            )
            self.admin = dict(
                models.create_user(conn, username="rel_admin", password_hash="x", nickname="Admin")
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

    def test_release_lifecycle_validation_and_history(self):
        default_cur = app_release.current_release()
        self.assertEqual(default_cur["data"]["version"], "1.0.0")

        with self.assertRaises(HTTPException) as non_admin:
            community._require_admin(self.user)
        self.assertEqual(non_admin.exception.status_code, 403)

        admin_user = community._require_admin(self.admin)
        with self.assertRaises(HTTPException) as bad_ver:
            app_release.publish_release(
                app_release.ReleaseRequest(version="bad version!"), admin=admin_user
            )
        self.assertEqual(bad_ver.exception.status_code, 422)

        with self.assertRaises(HTTPException) as bad_url:
            app_release.publish_release(
                app_release.ReleaseRequest(version="1.2.0", apk_url="javascript:alert(1)"),
                admin=admin_user,
            )
        self.assertEqual(bad_url.exception.status_code, 422)

        r1 = app_release.publish_release(
            app_release.ReleaseRequest(
                version="1.1.0",
                notes="Initial mobile release",
                apk_url="https://example.com/app-v1.1.0.apk",
            ),
            admin=admin_user,
        )
        self.assertEqual(r1["data"]["version"], "1.1.0")

        r2 = app_release.publish_release(
            app_release.ReleaseRequest(version="1.2.0", notes="Chat moderation"),
            admin=admin_user,
        )
        self.assertEqual(r2["data"]["version"], "1.2.0")

        cur = app_release.current_release()
        self.assertEqual(cur["data"]["version"], "1.2.0")

        history = app_release.public_release_history(limit=10)
        self.assertEqual([item["version"] for item in history["data"]["items"]], ["1.2.0", "1.1.0"])

        admin_list = app_release.list_releases(limit=10, _admin=admin_user)
        self.assertEqual([item["is_current"] for item in admin_list["items"]], [1, 0])

    def test_root_service_worker_route_allows_root_scope(self):
        resp = backend_app.service_worker()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Service-Worker-Allowed"), "/")


if __name__ == "__main__":
    unittest.main()
