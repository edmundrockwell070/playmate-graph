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


if __name__ == "__main__":
    unittest.main()
