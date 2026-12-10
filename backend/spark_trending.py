"""Read and publish the Steam player leaderboard produced by Spark."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time

DEFAULT_ROOT = Path(__file__).resolve().parents[1] / "data/out/steam_trending"
SOURCE = "steam_web_api"
DATA_KIND = "steam_current_players"
ENGINE = "spark_structured_streaming"
HISTORY_ROUNDS = 12


class SparkTrendUnavailable(Exception):
    pass


def utc_at(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds")


def publish_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
            stream.write("\n")
        for attempt in range(5):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.1 * (attempt + 1))
    finally:
        temporary.unlink(missing_ok=True)


def read_spark_trending(limit=20, now=None, path=None):
    path = Path(path or os.environ.get("TRENDING_SPARK_SNAPSHOT") or DEFAULT_ROOT / "latest.json")
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SparkTrendUnavailable("Steam 在线榜尚未收到采集结果，请启动 Steam 榜单采集任务。") from None
    except (OSError, ValueError):
        raise SparkTrendUnavailable("暂时无法读取 Steam 在线榜，请检查 Spark 作业。") from None

    try:
        if (snapshot["source"] != SOURCE or snapshot["data_kind"] != DATA_KIND
                or snapshot["engine"] != ENGINE or snapshot["schema_version"] != 1
                or not isinstance(snapshot["items"], list)):
            raise ValueError("unexpected snapshot")
        interval = int(snapshot["interval_seconds"])
        if interval < 60:
            raise ValueError("invalid polling interval")
        as_of = snapshot["as_of"]
        if as_of is None:
            if snapshot["items"]:
                raise ValueError("undated results")
            age = None
        else:
            stamp = datetime.fromisoformat(as_of)
            age = ((now or datetime.now(timezone.utc)) - stamp).total_seconds()
            if age < -15:
                raise ValueError("future snapshot")
        latest = snapshot["latest_attempt"]
        stale = (age is None or age > 2 * interval
                 or latest["covered_games"] == 0)
    except (KeyError, TypeError, ValueError):
        raise SparkTrendUnavailable("Steam 在线榜文件无效，请检查 Spark 作业版本。") from None

    return {**snapshot, "items": snapshot["items"][:limit], "stale": stale,
            "age_seconds": None if age is None else round(max(0, age), 1)}
