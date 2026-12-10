"""Integration checks for the offline Spark/GraphFrames to API path."""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

os.environ["DATA_MODE"] = "local"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import app
from service import get_service


class PersonalRecommendationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = get_service()
        cls.client = TestClient(app)

    def test_offline_artifacts_are_loaded(self):
        self.assertGreater(len(self.service.ranking.als), 0)
        self.assertGreater(len(self.service.ranking.pagerank), 0)
        self.assertGreater(len(self.service.ranking.als["synthetic-u00007"]), 10)

    def test_fused_scores_and_owned_game_filter(self):
        result = self.service.recommend_for_user("synthetic-u00007", 10)
        owned = self.service._user_library("synthetic-u00007")
        self.assertEqual(len(result["items"]), 10)
        self.assertTrue(all(item["appid"] not in owned for item in result["items"]))
        self.assertTrue(any(item["signals"]["als"] > 0 for item in result["items"]))
        self.assertTrue(any(item["signals"]["pagerank"] > 0 for item in result["items"]))
        self.assertEqual(result["items"], sorted(
            result["items"], key=lambda item: (-item["score"], item["appid"])))
        weights = result["explain"]["weights"]
        for item in result["items"]:
            self.assertTrue(all(0 <= value <= 1 for value in item["signals"].values()))
            score = sum(weights[name] * value
                        for name, value in item["signals"].items())
            self.assertAlmostEqual(item["score"], score, delta=0.001)

    def test_api_validation(self):
        good = self.client.get("/api/recommend/user/synthetic-u00007?topk=3")
        self.assertEqual(good.status_code, 200)
        self.assertEqual(len(good.json()["data"]["items"]), 3)
        self.assertEqual(self.client.get(
            "/api/recommend/user/synthetic-missing").status_code, 404)
        self.assertEqual(self.client.get(
            "/api/recommend/user/synthetic-u00007?topk=0").status_code, 422)

    @patch("steam_library._api_key", return_value="test")
    @patch("steam_library._request")
    def test_public_steam_profiles(self, request, key):
        account = "76561198000000001"
        def lookup(method, key, **params):
            if method == "ISteamUser/ResolveVanityURL":
                return {"success": 1, "steamid": account}
            minutes = (120, 1) if params["steamid"] == account else (0, 300)
            return {"game_count": 2, "games": [
                {"appid": 730, "playtime_forever": minutes[0]},
                {"appid": 413150, "playtime_forever": minutes[1]}]}
        request.side_effect = lookup
        def query(profile):
            response = self.client.get("/api/recommend/steam", params={"account": profile})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()["data"]
        first = query("https://steamcommunity.com/id/example/")
        self.assertEqual(first, query("https://steamcommunity.com/profiles/" + account))
        second = query("76561198000000002")
        self.assertEqual(first["seed_games"], 2)
        self.assertEqual(second["seed_games"], 1)
        self.assertNotEqual(first["profile_tags"], second["profile_tags"])
        self.assertNotEqual([g["appid"] for g in first["items"]],
                            [g["appid"] for g in second["items"]])
        for result in (first, second):
            self.assertTrue(result["items"])
            for game in result["items"]:
                self.assertNotIn(game["appid"], {"730", "413150"})
                self.assertEqual(set(game["signals"]), {"content", "graph", "popularity"})
                self.assertEqual(game["review_total"], self.service.games[game["appid"]]["review_total"])

    def test_review_volume_orders_equally_relevant_steam_games(self):
        seed = self.service.games["413150"]
        games = {"413150": seed}
        for aid, count in (("few", 10), ("many", 10000), ("cap", 50000),
                           ("above", 1000000), ("missing", None)):
            games[aid] = dict(seed, appid=aid, review_total=count)
        with patch.object(self.service, "games", games):
            result = self.service.recommend_for_steam("sample", {"413150": 60})
        items = result["items"]
        self.assertEqual([g["appid"] for g in items], ["above", "cap", "many", "few", "missing"])
        self.assertEqual(items[0]["signals"]["popularity"], 1)
        self.assertEqual(items[-1]["signals"]["popularity"], 0)
        weights = result["explain"]["weights"]
        self.assertAlmostEqual(sum(weights.values()), 1)
        for game in items:
            score = sum(weights[k] * v for k, v in game["signals"].items())
            self.assertAlmostEqual(game["score"], score, delta=.0001)

    @patch("steam_library._api_key", return_value="test")
    @patch("steam_library._request")
    def test_steam_visibility_and_input(self, request, key):
        endpoint = "/api/recommend/steam"
        for invalid in ("好友昵称", "12345678", "https://example.org/id/foo"):
            self.assertEqual(self.client.get(endpoint, params={"account": invalid}).status_code, 400)
        request.assert_not_called()
        params = {"account": "76561198000000001"}
        for body, status in (({}, 404), ({"game_count": 0}, 422),
                             ({"game_count": 1, "games": [{"appid": 99999999}]}, 422)):
            request.return_value = body
            self.assertEqual(self.client.get(endpoint, params=params).status_code, status)
        request.return_value = {"game_count": 1, "games": [{"appid": 730}]}
        data = self.client.get(endpoint, params=params).json()["data"]
        self.assertFalse(data["use_playtime"])
        self.assertTrue(data["items"])


if __name__ == "__main__":
    unittest.main()
