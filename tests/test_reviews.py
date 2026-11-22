"""Public Steam review integration without making network calls in the test suite."""

import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

os.environ["DATA_MODE"] = "local"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import app
import reviews


class FakeResponse:
    def __init__(self, data):
        self.data = json.dumps(data).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, _limit):
        return self.data


class ReviewTests(unittest.TestCase):
    def setUp(self):
        reviews._cache.clear()
        self.client = TestClient(app)

    def test_fetch_maps_real_response_and_reuses_cache(self):
        payload = {"response": {"query_summary": {"total_reviews": 10,
                   "total_positive": 8, "total_negative": 2}, "total_matching": 10,
                   "reviews": [{"recommendationid": "42", "review": "不错" * 400,
                                "voted_up": True, "language": "schinese",
                                "timestamp_created": 1700000000, "votes_up": 3,
                                "author": {"steamid": "76561198000000000",
                                           "playtime_at_review": 125}}]}}
        with patch.object(reviews, "urlopen", return_value=FakeResponse(payload)) as fetch:
            first = self.client.get("/api/game/730/reviews")
            second = self.client.get("/api/game/730/reviews")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["data"], second.json()["data"])
        self.assertEqual(fetch.call_count, 1)
        args = json.loads(parse_qs(urlparse(fetch.call_args.args[0].full_url).query)["input_json"][0])
        self.assertEqual(args["appid"], 730)
        self.assertEqual(args["languages"], ["schinese"])
        item = first.json()["data"]["reviews"][0]
        self.assertTrue(item["truncated"])
        self.assertEqual(item["playtime_hours"], 2.1)
        self.assertIn("/recommended/730/", item["review_url"])
        self.assertEqual(first.json()["data"]["summary"]["total_reviews"], 10)

    def test_invalid_query_and_unknown_game_do_not_contact_steam(self):
        with patch.object(reviews, "urlopen") as fetch:
            self.assertEqual(self.client.get("/api/game/0/reviews").status_code, 404)
            self.assertEqual(self.client.get("/api/game/730/reviews?language=bad").status_code, 422)
            self.assertEqual(self.client.get("/api/game/730/reviews?limit=11").status_code, 422)
        fetch.assert_not_called()

    def test_upstream_rate_limit_has_clear_error(self):
        with patch.object(reviews, "urlopen", side_effect=HTTPError("steam", 429, "", {}, None)):
            response = self.client.get("/api/game/730/reviews")
        self.assertEqual(response.status_code, 502)
        self.assertIn("频繁", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
