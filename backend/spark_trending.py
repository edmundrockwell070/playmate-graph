"""Read the optional Spark-produced simulated leaderboard snapshot."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path

DEFAULT_SNAPSHOT = (Path(__file__).resolve().parents[1] / "data" / "out"
                    / "spark_trending" / "latest.json")
MAX_AGE_SECONDS = 90


class SparkTrendUnavailable(Exception):
    pass


def read_spark_trending(limit=20, now=None, path=None):
    path = Path(path or os.environ.get("TRENDING_SPARK_SNAPSHOT") or DEFAULT_SNAPSHOT)
    try:
        with path.open("r", encoding="utf-8") as stream:
            snapshot = json.load(stream)
        if snapshot.get("simulation") is not True or snapshot.get("engine") != "spark_structured_streaming":
            raise ValueError("snapshot source marker is invalid")
        as_of = datetime.fromisoformat(snapshot["as_of"])
        if as_of.tzinfo is None:
            raise ValueError("snapshot timestamp has no timezone")
        age = ((now or datetime.now(timezone.utc)) - as_of).total_seconds()
        if age > MAX_AGE_SECONDS or age < -15:
            raise SparkTrendUnavailable("Spark 流式结果已过期，请重新启动独立的 Spark 演示脚本")
        if not isinstance(snapshot.get("items"), list):
            raise ValueError("snapshot has no items")
        snapshot["items"] = snapshot["items"][:limit]
        snapshot["age_seconds"] = round(max(0, age), 1)
        return snapshot
    except (FileNotFoundError, OSError):
        raise SparkTrendUnavailable("Spark 流式作业尚未产出榜单，请启动 D 盘的「启动 Spark 热度榜.cmd」") from None
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        raise SparkTrendUnavailable("Spark 榜单文件无效，请检查独立的 Spark 演示窗口") from None
