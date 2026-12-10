"""Verify the Spark community artifact is served consistently."""

import os
from pathlib import Path
import sys
import unittest

from fastapi.testclient import TestClient

os.environ["DATA_MODE"] = "local"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import app
from service import get_service


class GraphCommunityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = get_service()
        cls.client = TestClient(app)

    def test_communities_split_the_giant_component(self):
        result = self.service.communities.overview(limit=500, min_size=1)
        self.assertEqual(result["vertices"], sum(
            row["size"] for row in result["communities"]))
        self.assertGreater(result["community_count"], result["connected_components"])
        self.assertGreater(result["largest_component"],
                           result["communities"][0]["size"])
        self.assertGreater(result["undirected_edges"], 0)

    def test_detail_is_an_internal_graph_sample(self):
        communities = self.service.communities
        label = communities.overview()["communities"][0]["id"]
        result = communities.detail(label, graph_limit=25)
        nodes = {node["id"] for node in result["graph"]["nodes"]}
        self.assertEqual(len(nodes), 25)
        self.assertTrue(all(communities.labels[node.removeprefix("game:")] == label
                            for node in nodes))
        self.assertTrue(all(edge["source"] in nodes and edge["target"] in nodes
                            for edge in result["graph"]["edges"]))
        self.assertEqual(result["top_games"][0]["appid"],
                         communities.members[label][0])
        self.assertEqual(result["games"][0]["appid"],
                         communities.members[label][0])

    def test_search_index_contains_non_representative_games(self):
        communities = self.service.communities
        label = communities.labels["730"]
        matches = communities.by_label[label]["search_games"]
        game = next(g for g in matches if g["appid"] == "730")
        self.assertEqual(game["name"], "Counter-Strike 2")
        self.assertIn("反恐精英2", game["keys"])
        self.assertIn("cs2", game["keys"])

    def test_api_limits_and_unknown_community(self):
        listing = self.client.get("/api/graph/communities?limit=3&min_size=2")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(len(listing.json()["data"]["communities"]), 3)
        label = listing.json()["data"]["communities"][0]["id"]
        detail = self.client.get(f"/api/graph/community/{label}?graph_limit=20")
        self.assertEqual(detail.status_code, 200)
        self.assertLessEqual(len(detail.json()["data"]["graph"]["nodes"]), 20)
        self.assertEqual(self.client.get(
            "/api/graph/community/no-such-label").status_code, 404)
        self.assertEqual(self.client.get(
            "/api/graph/communities?limit=0").status_code, 422)


if __name__ == "__main__":
    unittest.main()
