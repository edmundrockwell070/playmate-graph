"""Unit tests for the SQLite FTS5 RAG index builder and retriever."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from data_source import FIELDS
from rag.build_index import build_rag_index
from rag.retriever import RagIndexUnavailable, RagRetriever
from rag.tokenizer import to_simplified


def _make_mr1_row(appid: str, name: str, genres: str, tags: str, price: str, is_free: str, coop: str, mp: str) -> str:
    row = {field: "0" for field in FIELDS}
    row.update(
        {
            "appid": appid,
            "name": name,
            "genres": genres,
            "tags": tags,
            "release_year": "2020",
            "price_usd": price,
            "is_free": is_free,
            "positive_rate": "0.91",
            "review_total": "12000",
            "coop": coop,
            "multiplayer": mp,
        }
    )
    return "\t".join(row[f] for f in FIELDS)


class RagIndexTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.out_dir = self.root / "out"
        self.nlp_dir = self.out_dir / "review_nlp"
        self.spark_dir = self.out_dir / "review_spark"
        self.nlp_dir.mkdir(parents=True)
        self.spark_dir.mkdir(parents=True)
        self.db_path = self.root / "rag_index.db"

        # Fixture mr1_clean.tsv with 2 games
        rows = [
            _make_mr1_row("100", "Coop Farm", "Indie|Simulation", "Co-op|Farming Sim|Relaxing", "14.99", "0", "1", "1"),
            _make_mr1_row("200", "Solo Horror", "Action", "Singleplayer|Horror|Difficult", "29.99", "0", "0", "0"),
        ]
        (self.out_dir / "mr1_clean.tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")

        # Deep review JSON for appid 100
        (self.nlp_dir / "100.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "appid": "100",
                    "absa": {
                        "axes": [
                            {
                                "aspect": "online",
                                "name": "服务器 / 联机",
                                "positive": 12,
                                "negative": 2,
                                "mixed": 0,
                                "uncertain": 1,
                                "positive_share": 0.857,
                                "radar_share": 0.857,
                            }
                        ]
                    },
                    "topics": [],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.spark_dir / "topics.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "games": {
                        "100": {
                            "analyzed_reviews": 500,
                            "topics": [
                                {
                                    "label": "recommended",
                                    "state": "complete",
                                    "topics": [{"title": "种田 / 联机", "keywords": ["种田", "联机", "朋友"], "count": 40, "share": 0.5}],
                                }
                            ],
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        # Evidence lines for 100 (includes Traditional Chinese, uncertain, low score, short noise)
        ev_100 = [
            {"aspect": "online", "evidence": "和朋友聯機種田很穩定", "recommendationid": "r1", "polarity": "positive", "model_score": 0.94},
            {"aspect": "performance", "evidence": "低配电脑也能流畅满帧运行", "recommendationid": "r2", "polarity": "positive", "model_score": 0.91},
            {"aspect": "online", "evidence": "不确定联机卡不卡", "recommendationid": "r3", "polarity": "uncertain", "model_score": 0.65},
            {"aspect": "performance", "evidence": "优化好", "recommendationid": "r4", "polarity": "positive", "model_score": 0.95},  # < 5 chars
            {"aspect": "online", "evidence": "偶尔会掉线一次", "recommendationid": "r5", "polarity": "negative", "model_score": 0.72},  # < 0.80
        ]
        (self.nlp_dir / "100.evidence.jsonl").write_text(
            "\n".join(json.dumps(x, ensure_ascii=False) for x in ev_100) + "\n", encoding="utf-8"
        )
        ev_200 = [
            {"aspect": "performance", "evidence": "游戏闪退严重无法启动", "recommendationid": "r9", "polarity": "negative", "model_score": 0.96},
        ]
        (self.nlp_dir / "200.evidence.jsonl").write_text(
            "\n".join(json.dumps(x, ensure_ascii=False) for x in ev_200) + "\n", encoding="utf-8"
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_traditional_to_simplified_normalization(self):
        self.assertEqual(to_simplified("聯機掉幀優化閃退"), "联机掉帧优化闪退")

    def test_build_filters_and_retrieval_isolation(self):
        stats = build_rag_index(out_dir=self.out_dir, rag_db_path=self.db_path)
        self.assertEqual(stats["games_count"], "2")
        self.assertEqual(stats["deep_review_games"], "1")
        # r1, r2 from 100 + r9 from 200 = 3 kept; r3 (uncertain), r4 (<5 chars), r5 (<0.80) filtered
        self.assertEqual(stats["evidence_count"], "3")

        retriever = RagRetriever(db_path=self.db_path, out_dir=self.out_dir)
        status = retriever.status()
        self.assertTrue(status["ready"])
        self.assertEqual(status["evidence_count"], "3")

        # Simplified query matches Traditional Chinese evidence ("聯機" -> "联机")
        hits_100 = retriever.search_evidence("100", query="联机 种田", aspect="online", topk=5)
        self.assertEqual(len(hits_100), 1)
        self.assertEqual(hits_100[0]["recommendationid"], "r1")

        # Strict appid isolation: searching "闪退" inside appid 100 never returns appid 200's r9
        no_leak = retriever.search_evidence("100", query="闪退", topk=5)
        self.assertEqual(no_leak, [])

        # Game profile search with budget & coop filter
        coop_games = retriever.search_games("种田 联机", max_price=20.0, only_coop=True, topk=5)
        self.assertEqual([g["appid"] for g in coop_games], ["100"])
        self.assertTrue(coop_games[0]["has_deep_review"])

        # Game digest includes ABSA + Spark LDA topics
        digest = retriever.get_game_digest("100")
        self.assertIsNotNone(digest)
        self.assertEqual(digest["indexed_evidence_counts"]["online"]["positive"], 1)
        self.assertEqual(digest["topics_summary"][0]["topics"][0]["title"], "种田 / 联机")

    def test_missing_index_raises_clear_error(self):
        missing = RagRetriever(db_path=self.root / "nonexistent.db", out_dir=self.out_dir)
        self.assertFalse(missing.status()["ready"])
        with self.assertRaises(RagIndexUnavailable):
            missing.search_evidence("100", query="优化")


if __name__ == "__main__":
    unittest.main()
