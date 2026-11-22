"""Epic price and review data must be matched and attributed correctly."""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

os.environ["DATA_MODE"] = "local"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import app
import epic_store


class EpicStoreTests(unittest.TestCase):
    def setUp(self):
        epic_store._cache.clear()
        self.client = TestClient(app)

    def test_exact_base_game_price_and_review_sources(self):
        preorder = {"id": "a" * 32, "title": "Cyberpunk 2077", "offerType": "BASE_GAME",
                    "urlSlug": "gingerprepurchase", "productSlug": "cyberpunk-2077"}
        live = {"id": "b" * 32, "title": "Cyberpunk 2077", "offerType": "BASE_GAME",
                "urlSlug": "cyberpunk", "productSlug": "cyberpunk-2077"}
        responses = [
            {"offers": [{"id": "c" * 32, "title": "Cyberpunk 2077 DLC",
                         "offerType": "DLC"}, preorder, live]},
            {"price": {"currencyCode": "CNY", "discountPrice": 29800,
                       "originalPrice": 39800, "discount": 25},
             "updatedAt": "2026-11-01T00:00:00Z"},
            {"elements": [{"title": "好玩", "content": {"type": "doc", "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "来自玩家的评论"}]}]},
                           "rating": 8, "verified": True}], "total": 1},
            {"criticAverage": 76, "recommendPercentage": 66,
             "url": "https://opencritic.com/game/8525/cyberpunk-2077",
             "reviews": [{"outlet": "PC Gamer", "body": "媒体短评",
                          "url": "https://www.pcgamer.com/review/"}]},
        ]
        with patch.object(epic_store, "_get_json", side_effect=responses) as request:
            first = self.client.get("/api/game/1091500/epic?country=CN")
            second = self.client.get("/api/game/1091500/epic?country=CN")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["data"], second.json()["data"])
        self.assertEqual(request.call_count, 4)
        data = first.json()["data"]
        self.assertEqual(data["offer"]["id"], "b" * 32)
        self.assertEqual(data["price"]["current_minor"], 29800)
        self.assertEqual(data["community_reviews"][0]["text"], "来自玩家的评论")
        self.assertEqual(data["critic_reviews"][0]["outlet"], "PC Gamer")
        self.assertEqual(data["critic_summary"]["average"], 76)

    def test_no_exact_match_does_not_show_another_games_price(self):
        with patch.object(epic_store, "_get_json", return_value={"offers": [
            {"id": "a" * 32, "title": "Rusty Lake", "offerType": "BASE_GAME"}]}) as request:
            response = self.client.get("/api/game/252490/epic")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["data"]["matched"])
        self.assertIsNone(response.json()["data"]["price"])
        self.assertEqual(request.call_count, 1)

    def test_invalid_country_unknown_game_and_upstream_error(self):
        self.assertEqual(self.client.get("/api/game/1091500/epic?country=GB").status_code, 422)
        self.assertEqual(self.client.get("/api/game/0/epic").status_code, 404)
        with patch.object(epic_store, "_get_json", side_effect=epic_store.EpicUnavailable("暂不可用")):
            response = self.client.get("/api/game/1091500/epic")
        self.assertEqual(response.status_code, 502)


if __name__ == "__main__":
    unittest.main()
