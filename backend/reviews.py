"""Fetch a small, cached page of public Steam player reviews."""

import json
import threading
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


STEAM_REVIEWS_URL = "https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/"
CACHE_SECONDS = 600
_cache = {}
_lock = threading.Lock()


class ReviewUnavailable(Exception):
    """The upstream review service did not return usable data."""


def _nonnegative_int(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def _format_review(raw, appid):
    author = raw.get("author") or {}
    steamid = str(author.get("steamid") or "")
    review_url = (f"https://steamcommunity.com/profiles/{steamid}/recommended/{appid}/"
                  if steamid.isascii() and steamid.isdigit() else
                  f"https://store.steampowered.com/app/{appid}/#app_reviews_hash")
    # Display a preview; the original review remains available at its Steam URL.
    content = str(raw.get("review") or "").strip()
    return {
        "recommendationid": str(raw.get("recommendationid") or ""),
        "text": content[:600] + ("…" if len(content) > 600 else ""),
        "truncated": len(content) > 600,
        "voted_up": bool(raw.get("voted_up")),
        "language": str(raw.get("language") or ""),
        "created_at": _nonnegative_int(raw.get("timestamp_created")),
        "playtime_hours": round(_nonnegative_int(author.get("playtime_at_review")) / 60, 1),
        "helpful_votes": _nonnegative_int(raw.get("votes_up")),
        "review_url": review_url,
    }


def get_reviews(appid: str, language: str = "schinese", sort: str = "helpful", limit: int = 6):
    if not appid.isascii() or not appid.isdigit() or not 0 < int(appid) <= 4294967295:
        raise ValueError("无效的 Steam AppID")
    if language not in ("schinese", "english", "all"):
        raise ValueError("不支持的评论语言")
    if sort not in ("helpful", "recent"):
        raise ValueError("不支持的评论排序")
    if not 1 <= limit <= 10:
        raise ValueError("评论数量必须为 1–10")

    cache_key = (appid, language, sort, limit)
    now = time.monotonic()
    with _lock:
        cached = _cache.get(cache_key)
        if cached and now - cached[0] < CACHE_SECONDS:
            return cached[1]

    params = {"appid": int(appid), "filter": 0 if sort == "helpful" else 1,
              "languages": [language], "num_per_page": limit,
              "purchase_type": 1, "display_language": "schinese"}
    url = STEAM_REVIEWS_URL + "?" + urlencode({"input_json": json.dumps(params, separators=(",", ":"))})
    request = Request(url, headers={"User-Agent": "PlayMateGraph/1.0 (public reviews)"})
    try:
        with urlopen(request, timeout=10) as response:
            payload = response.read(1_000_001)
        if len(payload) > 1_000_000:
            raise ReviewUnavailable("Steam 评论响应过大")
        body = json.loads(payload)
        data = body["response"]
        if not isinstance(data, dict) or not isinstance(data.get("reviews"), list):
            raise ValueError("missing reviews")
    except HTTPError as exc:
        detail = "Steam 评论接口请求过于频繁，请稍后再试" if exc.code == 429 else "Steam 评论接口暂时不可用"
        raise ReviewUnavailable(detail) from exc
    except (URLError, TimeoutError, OSError, ValueError, KeyError, TypeError) as exc:
        raise ReviewUnavailable("暂时无法获取 Steam 玩家评论，请稍后重试") from exc

    summary = data.get("query_summary") or {}
    result = {
        "appid": appid,
        "source": "Steam 玩家评测",
        "source_url": f"https://store.steampowered.com/app/{appid}/#app_reviews_hash",
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "language": language,
        "sort": sort,
        "summary": {
            "total_reviews": _nonnegative_int(summary.get("total_reviews")),
            "total_positive": _nonnegative_int(summary.get("total_positive")),
            "total_negative": _nonnegative_int(summary.get("total_negative")),
            "total_matching": _nonnegative_int(data.get("total_matching")),
        },
        "reviews": [_format_review(item, appid) for item in data["reviews"][:limit]
                    if isinstance(item, dict)],
    }
    with _lock:
        _cache[cache_key] = (time.monotonic(), result)
    return result
