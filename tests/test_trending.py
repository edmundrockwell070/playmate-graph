import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import URLError

os.environ["DATA_MODE"] = "local"
project = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(project / "backend"))
sys.path.insert(0, str(project / "spark"))

from fastapi.testclient import TestClient
from app import app
from spark_trending import DATA_KIND, ENGINE, SOURCE, publish_json
from trend_event_producer import SteamPlayers, SteamRateLimit, choose_games, collect_sweep


class SteamPollTests(unittest.TestCase):
    def test_list_selection_and_appid_validation(self):
        games = {"10": {"ccu": 20}, "20": {"ccu": 12}, "30": {"ccu": 90}}
        self.assertEqual(choose_games(games, None, 2), ["30", "10"])
        self.assertEqual(choose_games(games, "20, 10,20", 1), ["20", "10"])
        for invalid in ("10,0", "10,999999999999", "10,abc", "10,"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                choose_games(games, invalid, 10)

    def test_failed_request_cannot_become_zero_online(self):
        client = Mock()
        client.fetch.side_effect = [0, URLError("unavailable"), URLError("still unavailable"), 205]
        with patch("trend_event_producer.time.sleep"):
            sweep, cooldown = collect_sweep(["10", "20", "30"], client, 300)
        self.assertEqual(sweep["scheduled_games"], 3)
        self.assertEqual([(item["appid"], item["players"]) for item in sweep["samples"]],
                         [("10", 0), ("30", 205)])
        self.assertIsNone(cooldown)

    def test_rate_limit_stops_sweep_and_respects_retry_after(self):
        client = Mock()
        client.fetch.side_effect = [150, SteamRateLimit("900")]
        with patch("trend_event_producer.time.sleep"):
            sweep, cooldown = collect_sweep(["10", "20", "30"], client, 300)
        self.assertEqual([item["appid"] for item in sweep["samples"]], ["10"])
        self.assertEqual(client.fetch.call_count, 2)
        self.assertEqual(cooldown, 900)
        self.assertIn("retry_not_before", sweep)

    @patch.dict(os.environ, {"PLAYMATE_STEAM_PLAYERS_WINDOWS_PYTHON": ""})
    def test_only_successful_steam_response_supplies_player_count(self):
        client = SteamPlayers()
        with patch.object(client, "opener") as opener:
            stream = opener.open.return_value.__enter__.return_value
            stream.read.side_effect = [
                b'{"response":{"player_count":0,"result":1}}',
                b'{"response":{"player_count":0,"result":42}}',
                b'{"response":{"player_count":true,"result":1}}',
            ]
            self.assertEqual(client.fetch("730"), 0)
            for _ in range(2):
                with self.assertRaises(ValueError):
                    client.fetch("730")
            self.assertIn("appid=730", opener.open.call_args.args[0].full_url)


class TrendApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "latest.json"
        env = patch.dict(os.environ, {"TRENDING_SPARK_SNAPSHOT": str(self.path)})
        env.start()
        self.addCleanup(env.stop)
        now = datetime.now(timezone.utc).isoformat()
        self.snapshot = {
            "schema_version": 1, "source": SOURCE, "data_kind": DATA_KIND, "engine": ENGINE,
            "as_of": now, "interval_seconds": 300,
            "latest_attempt": {"checked_at": now, "scheduled_games": 2, "covered_games": 2, "failed_games": 0},
            "items": [{"appid": "10", "players": 72}, {"appid": "20", "players": 45}],
        }

    def test_both_endpoints_serve_only_live_steam_snapshot(self):
        self.assertEqual(self.client.get("/api/trending").status_code, 503)
        publish_json(self.path, {"simulation": True, "engine": ENGINE, "items": []})
        self.assertEqual(self.client.get("/api/trending").status_code, 503)
        publish_json(self.path, self.snapshot)
        for url in ("/api/trending", "/api/trending/spark"):
            response = self.client.get(url, params={"limit": 1})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")
            result = response.json()
            self.assertEqual(result["meta"]["data_kind"], DATA_KIND)
            self.assertEqual(result["data"]["items"], [{"appid": "10", "players": 72}])
            self.assertFalse(result["data"]["stale"])
        self.assertEqual(self.client.get("/api/trending?limit=51").status_code, 422)

    def test_stale_and_empty_polls_are_explicit(self):
        self.snapshot["as_of"] = (datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat()
        publish_json(self.path, self.snapshot)
        self.assertTrue(self.client.get("/api/trending").json()["data"]["stale"])
        self.snapshot["as_of"] = datetime.now(timezone.utc).isoformat()
        self.snapshot["latest_attempt"].update(covered_games=0, failed_games=2)
        publish_json(self.path, self.snapshot)
        payload = self.client.get("/api/trending").json()["data"]
        self.assertTrue(payload["stale"])
        self.assertEqual(len(payload["items"]), 2)
        self.snapshot.update(as_of=None, items=[])
        publish_json(self.path, self.snapshot)
        payload = self.client.get("/api/trending").json()["data"]
        self.assertIsNone(payload["age_seconds"])
        self.assertEqual(payload["items"], [])


if __name__ == "__main__":
    unittest.main()
