"""Read offline Spark ALS and GraphFrames outputs for online ranking."""

import csv
import math
from collections import defaultdict
from pathlib import Path


OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "out"


def _parts(directory):
    return sorted(path for path in directory.glob("part-*")
                  if path.is_file() and not path.name.endswith(".crc"))


class RankingArtifacts:
    def __init__(self, out_dir=OUT_DIR):
        out_dir = Path(out_dir)
        self.als = self._load_als(out_dir / "als_spark_prod.tsv_dir")
        self.pagerank = self._load_pagerank(out_dir / "graph_analysis" / "pagerank")
        peak = max(self.pagerank.values(), default=0.0)
        self._pagerank_scale = math.log1p(peak) if peak > 0 else 1.0

    @staticmethod
    def _load_als(directory):
        by_user = defaultdict(list)
        for path in _parts(directory):
            with path.open(encoding="utf-8", newline="") as stream:
                for row in csv.reader(stream, delimiter="\t"):
                    if len(row) != 4:
                        continue
                    user_id, rank, appid, score = row
                    try:
                        rank, score = int(rank), float(score)
                    except ValueError:
                        continue
                    if rank < 1 or not math.isfinite(score):
                        continue
                    by_user[user_id].append((rank, appid, score))
        return {user_id: sorted(items) for user_id, items in by_user.items()}

    @staticmethod
    def _load_pagerank(directory):
        scores = {}
        for path in _parts(directory):
            with path.open(encoding="utf-8", newline="") as stream:
                for row in csv.DictReader(stream):
                    try:
                        score = float(row["pagerank"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if math.isfinite(score) and score >= 0:
                        scores[row["id"]] = score
        return scores

    def pagerank_score(self, appid):
        raw = self.pagerank.get(str(appid), 0.0)
        return math.log1p(raw) / self._pagerank_scale
