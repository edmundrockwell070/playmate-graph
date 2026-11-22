"""Integration checks for the offline Spark/GraphFrames to API path."""

import os
from pathlib import Path
import sys
import unittest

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


if __name__ == "__main__":
    unittest.main()
