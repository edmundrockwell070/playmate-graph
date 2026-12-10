"""Keep game search consistent for letter case and common game nicknames."""

import os
from pathlib import Path
import sys
import unittest

from fastapi.testclient import TestClient

os.environ["DATA_MODE"] = "local"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import app


class SearchCaseAliasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def test_short_game_search_uses_one_alias_for_both_cases(self):
        for query in ("cs2", "CS2", "Cs2", "Counter-Strike 2",
                      "counter strike 2"):
            result = self.client.get("/api/search", params={"q": query})
            self.assertEqual(result.status_code, 200)
            self.assertIn("730", [g["appid"] for g in result.json()["data"]])

    def test_catalog_search_uses_same_case_and_alias_rules(self):
        for query in ("cs2", "CS2", "Counter-Strike 2"):
            result = self.client.get("/api/catalog/search", params={"q": query})
            self.assertEqual(result.status_code, 200)
            self.assertIn("730", [g["appid"] for g in result.json()["data"]["items"]])

    def test_chinese_titles_fragments_and_original_names(self):
        for query in ("星露谷物语", "露谷", "星露谷物語", "星露 物语", "stardew"):
            with self.subTest(query=query):
                short = self.client.get("/api/search", params={"q": query}).json()["data"]
                catalog = self.client.get("/api/catalog/search", params={"q": query}).json()["data"]
                for rows in (short, catalog["items"]):
                    game = next(g for g in rows if g["appid"] == "413150")
                    self.assertEqual(game["name"], "Stardew Valley")
                    self.assertEqual(game["name_zh"], "星露谷物语")
                    self.assertEqual(sum(g["appid"] == "413150" for g in rows), 1)

    def test_exact_title_precedes_sequel_and_nickname_matches(self):
        for query, expected in (("空洞骑士", "367520"), ("老头环", "1245620"),
                                ("半衰期２", "220")):
            with self.subTest(query=query):
                rows = self.client.get("/api/search", params={"q": query, "limit": 1}).json()["data"]
                self.assertEqual(rows[0]["appid"], expected)


if __name__ == "__main__":
    unittest.main()
