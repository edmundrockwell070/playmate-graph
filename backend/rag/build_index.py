"""Build the local SQLite FTS5 RAG index from existing PlayMate Graph offline artifacts.

Usage:
    python backend/rag/build_index.py
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from data_source import FIELDS, _split, _to_float, _to_int
from rag.tokenizer import tokenize_for_fts
from search_terms import LOCALIZED_NAMES

DEFAULT_RAG_DB = PROJECT_ROOT / "data" / "rag_index.db"
OUT_DIR = PROJECT_ROOT / "data" / "out"
MIN_EVIDENCE_SCORE = 0.80
MIN_EVIDENCE_CHARS = 5
VALID_POLARITIES = {"positive", "negative"}


def _compact_len(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def _load_spark_topics(topics_path: Path) -> dict[str, list]:
    if not topics_path.is_file():
        return {}
    try:
        payload = json.loads(topics_path.read_text(encoding="utf-8"))
        games = payload.get("games", {})
        return {
            str(appid): entry.get("topics", [])
            for appid, entry in games.items()
            if isinstance(entry, dict)
        }
    except (OSError, ValueError):
        return {}


def _summarize_absa(nlp_payload: dict) -> list[dict]:
    axes = nlp_payload.get("absa", {}).get("axes", [])
    summary = []
    for axis in axes:
        pos = int(axis.get("positive") or 0)
        neg = int(axis.get("negative") or 0)
        total = pos + neg
        summary.append(
            {
                "aspect": axis.get("aspect"),
                "name": axis.get("name"),
                "positive": pos,
                "negative": neg,
                "mixed": int(axis.get("mixed") or 0),
                "uncertain": int(axis.get("uncertain") or 0),
                "positive_share": axis.get("positive_share"),
                "radar_share": axis.get("radar_share"),
                "sample_total": total,
            }
        )
    return summary


def _summarize_topics(topic_groups: list[dict]) -> list[dict]:
    out = []
    for group in topic_groups:
        if group.get("state") != "complete":
            continue
        topics = [
            {
                "title": t.get("title"),
                "keywords": t.get("keywords", [])[:7],
                "count": int(t.get("count") or 0),
                "share": t.get("share"),
            }
            for t in group.get("topics", [])
        ]
        out.append({"label": group.get("label"), "topics": topics})
    return out


def _format_absa_text(absa_summary: list[dict]) -> str:
    parts = []
    for ax in absa_summary:
        total = ax.get("sample_total", 0)
        if total <= 0:
            continue
        share = ax.get("positive_share")
        pct = f"{round(share * 100)}%" if isinstance(share, (int, float)) else "-"
        parts.append(f"{ax['name']}(正{ax['positive']}/负{ax['negative']},好评比{pct})")
    return " ".join(parts)


def _format_topics_text(topics_summary: list[dict]) -> str:
    parts = []
    for group in topics_summary:
        tag = "推荐热词" if group.get("label") == "recommended" else "差评热词"
        words = []
        for t in group.get("topics", []):
            words.extend(t.get("keywords", [])[:5])
        if words:
            parts.append(f"{tag}:{' '.join(dict.fromkeys(words))}")
    return " ".join(parts)


def _create_rag_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE game_profiles (
            appid TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            zh_names TEXT NOT NULL,
            genres TEXT NOT NULL,
            tags TEXT NOT NULL,
            price_usd REAL,
            is_free INTEGER NOT NULL DEFAULT 0,
            coop INTEGER NOT NULL DEFAULT 0,
            multiplayer INTEGER NOT NULL DEFAULT 0,
            positive_rate REAL,
            review_total INTEGER NOT NULL DEFAULT 0,
            has_deep_review INTEGER NOT NULL DEFAULT 0,
            absa_summary_json TEXT NOT NULL DEFAULT '[]',
            topics_summary_json TEXT NOT NULL DEFAULT '[]',
            profile_text TEXT NOT NULL
        );

        CREATE VIRTUAL TABLE game_profiles_fts USING fts5(
            appid UNINDEXED,
            tokens,
            tokenize='ascii'
        );

        CREATE TABLE review_evidence (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            appid TEXT NOT NULL,
            aspect TEXT NOT NULL,
            polarity TEXT NOT NULL,
            recommendationid TEXT NOT NULL,
            model_score REAL NOT NULL,
            evidence_text TEXT NOT NULL,
            UNIQUE(appid, aspect, recommendationid, evidence_text)
        );

        CREATE INDEX idx_review_evidence_lookup
            ON review_evidence(appid, aspect, polarity, model_score DESC);

        CREATE VIRTUAL TABLE review_evidence_fts USING fts5(
            evidence_id UNINDEXED,
            appid UNINDEXED,
            aspect UNINDEXED,
            polarity UNINDEXED,
            tokens,
            tokenize='ascii'
        );
        """
    )


def build_rag_index(
    out_dir: Path = OUT_DIR,
    rag_db_path: Path = DEFAULT_RAG_DB,
    min_score: float = MIN_EVIDENCE_SCORE,
    min_chars: int = MIN_EVIDENCE_CHARS,
) -> dict:
    t0 = time.perf_counter()
    clean_tsv = out_dir / "mr1_clean.tsv"
    if not clean_tsv.is_file():
        raise FileNotFoundError(f"未找到目录产物: {clean_tsv}")

    nlp_dir = out_dir / "review_nlp"
    spark_topics = _load_spark_topics(out_dir / "review_spark" / "topics.json")

    rag_db_path = Path(rag_db_path)
    rag_db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_db_path = rag_db_path.with_name(rag_db_path.name + ".tmp")
    if tmp_db_path.exists():
        tmp_db_path.unlink()

    conn = sqlite3.connect(str(tmp_db_path))
    conn.execute("PRAGMA synchronous = OFF")
    conn.execute("PRAGMA journal_mode = MEMORY")
    conn.execute("PRAGMA temp_store = MEMORY")
    _create_rag_schema(conn)

    # 1. Index all games in mr1_clean.tsv
    games_count = 0
    deep_review_games = 0
    profile_rows = []
    profile_fts_rows = []

    with clean_tsv.open("r", encoding="utf-8") as stream:
        for line in stream:
            parts = line.rstrip("\r\n").split("\t")
            if len(parts) < len(FIELDS):
                continue
            rec = dict(zip(FIELDS, parts[: len(FIELDS)]))
            appid = rec["appid"]
            zh_tuple = LOCALIZED_NAMES.get(appid, ())
            zh_names = " / ".join(zh_tuple)
            genres = ", ".join(_split(rec["genres"]))
            tags = ", ".join(_split(rec["tags"]))
            price_usd = _to_float(rec["price_usd"])
            is_free = _to_int(rec["is_free"])
            coop = _to_int(rec["coop"])
            multiplayer = _to_int(rec["multiplayer"])
            positive_rate = _to_float(rec["positive_rate"])
            review_total = _to_int(rec["review_total"])

            nlp_file = nlp_dir / f"{appid}.json"
            absa_summary = []
            topics_summary = []
            has_deep = 0
            if nlp_file.is_file():
                try:
                    nlp_data = json.loads(nlp_file.read_text(encoding="utf-8"))
                    has_deep = 1
                    deep_review_games += 1
                    absa_summary = _summarize_absa(nlp_data)
                    raw_topics = spark_topics.get(appid) or nlp_data.get("topics", [])
                    topics_summary = _summarize_topics(raw_topics)
                except (OSError, ValueError):
                    has_deep = 0

            price_desc = "免费" if is_free else (f"${price_usd:.2f}" if price_usd is not None else "价格未知")
            coop_desc = "支持联机合作" if (coop or multiplayer) else "单机为主"
            absa_text = _format_absa_text(absa_summary)
            topics_text = _format_topics_text(topics_summary)

            profile_text = " | ".join(
                seg
                for seg in [
                    f"{rec['name']} {zh_names}".strip(),
                    f"类型: {genres}" if genres else "",
                    f"标签: {tags}" if tags else "",
                    f"价格: {price_desc}",
                    coop_desc,
                    f"方面口碑: {absa_text}" if absa_text else "",
                    topics_text,
                ]
                if seg
            )
            profile_rows.append(
                (
                    appid,
                    rec["name"],
                    zh_names,
                    genres,
                    tags,
                    price_usd,
                    is_free,
                    coop,
                    multiplayer,
                    positive_rate,
                    review_total,
                    has_deep,
                    json.dumps(absa_summary, ensure_ascii=False),
                    json.dumps(topics_summary, ensure_ascii=False),
                    profile_text,
                )
            )
            profile_fts_rows.append((appid, tokenize_for_fts(profile_text)))
            games_count += 1

    conn.executemany(
        """
        INSERT INTO game_profiles (
            appid, name, zh_names, genres, tags, price_usd, is_free,
            coop, multiplayer, positive_rate, review_total, has_deep_review,
            absa_summary_json, topics_summary_json, profile_text
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        profile_rows,
    )
    conn.executemany("INSERT INTO game_profiles_fts (appid, tokens) VALUES (?, ?)", profile_fts_rows)

    # 2. Index filtered evidence fragments from *.evidence.jsonl
    evidence_count = 0
    skipped_low_score = 0
    skipped_short = 0
    skipped_dup = 0
    evidence_files = 0

    if nlp_dir.is_dir():
        for path in sorted(nlp_dir.glob("*.evidence.jsonl")):
            appid = path.name[: -len(".evidence.jsonl")]
            if not appid.isdigit():
                continue
            evidence_files += 1
            seen_in_file: set[tuple[str, str, str]] = set()
            batch_rows = []
            with path.open("r", encoding="utf-8") as stream:
                for line in stream:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except ValueError:
                        continue
                    polarity = item.get("polarity")
                    score = item.get("model_score")
                    if polarity not in VALID_POLARITIES or not isinstance(score, (int, float)) or score < min_score:
                        skipped_low_score += 1
                        continue
                    text = (item.get("evidence") or "").strip()
                    if _compact_len(text) < min_chars:
                        skipped_short += 1
                        continue
                    aspect = str(item.get("aspect") or "").strip()
                    rec_id = str(item.get("recommendationid") or "").strip()
                    if not aspect or not rec_id:
                        continue
                    dedup_key = (aspect, rec_id, text)
                    if dedup_key in seen_in_file:
                        skipped_dup += 1
                        continue
                    seen_in_file.add(dedup_key)
                    batch_rows.append((appid, aspect, polarity, rec_id, float(score), text))

            for row in batch_rows:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO review_evidence (
                        appid, aspect, polarity, recommendationid, model_score, evidence_text
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    row,
                )
                if cur.rowcount > 0:
                    ev_id = cur.lastrowid
                    conn.execute(
                        """
                        INSERT INTO review_evidence_fts (
                            evidence_id, appid, aspect, polarity, tokens
                        ) VALUES (?, ?, ?, ?, ?)
                        """,
                        (ev_id, row[0], row[1], row[2], tokenize_for_fts(row[5])),
                    )
                    evidence_count += 1

    elapsed = round(time.perf_counter() - t0, 2)
    meta = {
        "schema_version": "1",
        "built_at": datetime.now(timezone.utc).isoformat(),
        "elapsed_seconds": str(elapsed),
        "games_count": str(games_count),
        "deep_review_games": str(deep_review_games),
        "evidence_files": str(evidence_files),
        "evidence_count": str(evidence_count),
        "skipped_low_score": str(skipped_low_score),
        "skipped_short": str(skipped_short),
        "skipped_dup": str(skipped_dup),
        "min_evidence_score": str(min_score),
    }
    conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", list(meta.items()))
    conn.commit()
    conn.close()

    os.replace(tmp_db_path, rag_db_path)
    return {
        **meta,
        "db_path": str(rag_db_path),
        "db_bytes": rag_db_path.stat().st_size,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build SQLite FTS5 RAG index for PlayMate Graph.")
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    parser.add_argument("--db", type=Path, default=DEFAULT_RAG_DB)
    parser.add_argument("--min-score", type=float, default=MIN_EVIDENCE_SCORE)
    parser.add_argument("--min-chars", type=int, default=MIN_EVIDENCE_CHARS)
    args = parser.parse_args()

    stats = build_rag_index(
        out_dir=args.out_dir,
        rag_db_path=args.db,
        min_score=args.min_score,
        min_chars=args.min_chars,
    )
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
