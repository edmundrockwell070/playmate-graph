"""Retriever over the local SQLite FTS5 game-profile and review-evidence index."""
import json
import os
import sqlite3
from pathlib import Path
from typing import Optional

from rag.tokenizer import build_fts_query

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RAG_DB = PROJECT_ROOT / "data" / "rag_index.db"
OUT_DIR = PROJECT_ROOT / "data" / "out"


def get_rag_db_path() -> Path:
    configured = os.environ.get("PLAYMATE_RAG_DB_PATH", "").strip()
    if configured:
        return Path(configured)
    return DEFAULT_RAG_DB


class RagIndexUnavailable(RuntimeError):
    """Raised when the offline RAG index file has not been built yet."""


class RagRetriever:
    def __init__(self, db_path: Optional[Path] = None, out_dir: Path = OUT_DIR):
        self.db_path = Path(db_path) if db_path else get_rag_db_path()
        self.out_dir = Path(out_dir)

    def _connect(self) -> sqlite3.Connection:
        if not self.db_path.is_file():
            raise RagIndexUnavailable(
                f"RAG 索引尚未构建 ({self.db_path})，请先运行: python backend/rag/build_index.py"
            )
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def status(self) -> dict:
        if not self.db_path.is_file():
            return {"ready": False, "db_path": str(self.db_path)}
        conn = self._connect()
        try:
            rows = conn.execute("SELECT key, value FROM meta").fetchall()
            meta = {r["key"]: r["value"] for r in rows}
            return {"ready": True, "db_path": str(self.db_path), **meta}
        finally:
            conn.close()

    def search_games(
        self,
        query: str,
        *,
        max_price: Optional[float] = None,
        only_coop: bool = False,
        has_deep_review: Optional[bool] = None,
        topk: int = 10,
    ) -> list[dict]:
        fts_expr = build_fts_query(query)
        where_clauses = []
        params: list = []

        if max_price is not None:
            where_clauses.append("(g.is_free = 1 OR (g.price_usd IS NOT NULL AND g.price_usd <= ?))")
            params.append(float(max_price))
        if only_coop:
            where_clauses.append("(g.coop = 1 OR g.multiplayer = 1)")
        if has_deep_review is not None:
            where_clauses.append("g.has_deep_review = ?")
            params.append(1 if has_deep_review else 0)

        extra_where = (" AND " + " AND ".join(where_clauses)) if where_clauses else ""

        conn = self._connect()
        try:
            if fts_expr:
                sql = f"""
                    SELECT g.*, bm25(game_profiles_fts) AS bm25_rank
                    FROM game_profiles_fts f
                    JOIN game_profiles g ON g.appid = f.appid
                    WHERE game_profiles_fts MATCH ?
                    {extra_where}
                    ORDER BY bm25_rank ASC, g.has_deep_review DESC, g.review_total DESC
                    LIMIT ?
                """
                rows = conn.execute(sql, [fts_expr, *params, topk]).fetchall()
            else:
                where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
                sql = f"""
                    SELECT g.*, 0.0 AS bm25_rank
                    FROM game_profiles g
                    {where_sql}
                    ORDER BY g.has_deep_review DESC, g.review_total DESC
                    LIMIT ?
                """
                rows = conn.execute(sql, [*params, topk]).fetchall()

            return [self._serialize_game_row(r) for r in rows]
        finally:
            conn.close()

    @staticmethod
    def _serialize_game_row(row: sqlite3.Row) -> dict:
        return {
            "appid": row["appid"],
            "name": row["name"],
            "zh_names": row["zh_names"],
            "genres": row["genres"],
            "tags": row["tags"],
            "price_usd": row["price_usd"],
            "is_free": bool(row["is_free"]),
            "coop": bool(row["coop"]),
            "multiplayer": bool(row["multiplayer"]),
            "positive_rate": row["positive_rate"],
            "review_total": row["review_total"],
            "has_deep_review": bool(row["has_deep_review"]),
            "absa_summary": json.loads(row["absa_summary_json"]),
            "topics_summary": json.loads(row["topics_summary_json"]),
        }

    def get_game_digest(self, appid: str) -> Optional[dict]:
        appid = str(appid).strip()
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM game_profiles WHERE appid = ?", (appid,)).fetchone()
            if not row:
                return None
            digest = self._serialize_game_row(row)
            counts = {}
            for c in conn.execute(
                "SELECT aspect, polarity, COUNT(*) AS cnt "
                "FROM review_evidence WHERE appid = ? GROUP BY aspect, polarity",
                (appid,),
            ).fetchall():
                counts.setdefault(c["aspect"], {})[c["polarity"]] = c["cnt"]
            digest["indexed_evidence_counts"] = counts
            return digest
        finally:
            conn.close()

    def search_evidence(
        self,
        appid: str,
        *,
        query: str = "",
        aspect: Optional[str] = None,
        polarity: Optional[str] = None,
        topk: int = 6,
    ) -> list[dict]:
        appid = str(appid).strip()
        filters = ["e.appid = ?"]
        filter_params: list = [appid]
        if aspect:
            filters.append("e.aspect = ?")
            filter_params.append(aspect)
        if polarity:
            filters.append("e.polarity = ?")
            filter_params.append(polarity)
        where_sql = " AND ".join(filters)

        fts_expr = build_fts_query(query) if query and query.strip() else ""
        conn = self._connect()
        try:
            results: list[dict] = []
            seen_ids: set[int] = set()

            if fts_expr:
                sql = f"""
                    SELECT e.*, bm25(review_evidence_fts) AS bm25_rank
                    FROM review_evidence_fts f
                    JOIN review_evidence e ON e.id = f.evidence_id
                    WHERE review_evidence_fts MATCH ? AND {where_sql}
                    ORDER BY bm25_rank ASC, e.model_score DESC
                    LIMIT ?
                """
                for r in conn.execute(sql, [fts_expr, *filter_params, topk]).fetchall():
                    seen_ids.add(r["id"])
                    results.append(self._serialize_evidence_row(r, match_type="fts"))

            # Backfill with highest-confidence evidence for the requested scope if FTS hits < topk
            if len(results) < topk and not query.strip():
                sql = f"""
                    SELECT e.*, 0.0 AS bm25_rank
                    FROM review_evidence e
                    WHERE {where_sql}
                    ORDER BY e.model_score DESC, e.id ASC
                    LIMIT ?
                """
                for r in conn.execute(sql, [*filter_params, topk]).fetchall():
                    if r["id"] not in seen_ids:
                        seen_ids.add(r["id"])
                        results.append(self._serialize_evidence_row(r, match_type="top_score"))
                        if len(results) >= topk:
                            break
            return results
        finally:
            conn.close()

    @staticmethod
    def _serialize_evidence_row(row: sqlite3.Row, match_type: str) -> dict:
        return {
            "appid": row["appid"],
            "aspect": row["aspect"],
            "polarity": row["polarity"],
            "recommendationid": row["recommendationid"],
            "model_score": round(float(row["model_score"]), 4),
            "evidence": row["evidence_text"],
            "match_type": match_type,
        }


def get_retriever() -> RagRetriever:
    return RagRetriever()
