"""On-demand Epic offer prices and clearly attributed review excerpts via EGData."""

import json
import re
import threading
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen


API_ROOT = "https://api.egdata.app/"
CACHE_SECONDS = 900
_cache = {}
_lock = threading.Lock()


class EpicUnavailable(Exception):
    """The public data provider could not complete this request."""


def _get_json(path, params=None):
    url = API_ROOT + path + ("?" + urlencode(params) if params else "")
    request = Request(url, headers={"User-Agent": "PlayMateGraph/1.0 (Epic price and reviews)"})
    try:
        with urlopen(request, timeout=12) as response:
            payload = response.read(4_000_001)
        if len(payload) > 4_000_000:
            raise EpicUnavailable("Epic 数据响应过大")
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise ValueError("unexpected response")
        return data
    except HTTPError as exc:
        if exc.code == 404:
            return None
        if exc.code == 429:
            raise EpicUnavailable("Epic 数据接口请求频繁，请稍后再试") from exc
        raise EpicUnavailable("Epic 数据接口暂时不可用") from exc
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        raise EpicUnavailable("暂时无法获取 Epic 数据，请稍后重试") from exc


def _normalized(name):
    return "".join(ch for ch in str(name).casefold() if ch.isalnum())


def _safe_url(value):
    text = str(value or "")
    parsed = urlparse(text)
    return text if parsed.scheme == "https" and parsed.netloc else None


def _plain_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return " ".join(filter(None, (_plain_text(item) for item in value)))
    if isinstance(value, dict):
        if isinstance(value.get("text"), str):
            return value["text"]
        return _plain_text(value.get("content", []))
    return ""


def _excerpt(value, maximum):
    text = re.sub(r"\s+", " ", _plain_text(value)).strip()
    return text[:maximum] + ("…" if len(text) > maximum else "")


def _offer_url(offer):
    slug = str(offer.get("productSlug") or "").strip("/")
    if re.fullmatch(r"[a-zA-Z0-9-]+", slug):
        return f"https://store.epicgames.com/zh-CN/p/{slug}"
    return None


def _pick_offer(name, offers):
    exact = [offer for offer in offers if isinstance(offer, dict)
             and offer.get("offerType") == "BASE_GAME"
             and _normalized(offer.get("title")) == _normalized(name)
             and re.fullmatch(r"[a-fA-F0-9]{32}", str(offer.get("id") or ""))]
    if not exact:
        return None
    # Multiple catalog records may share a title. Prefer the live product
    # offer over an older preorder record.
    return min(exact, key=lambda offer: (
        bool(re.search(r"pre.?purchase|pre.?order", str(offer.get("urlSlug") or ""), re.I)),
        not bool(_offer_url(offer)),
        str(offer.get("id")),
    ))


def get_epic_data(appid: str, game_name: str, country: str = "CN"):
    if country not in ("CN", "US"):
        raise ValueError("仅支持中国和美国商店价格")
    key = (appid, country)
    now = time.monotonic()
    with _lock:
        cached = _cache.get(key)
        if cached and now - cached[0] < CACHE_SECONDS:
            return cached[1]

    search = _get_json("search/v2/search", {"title": game_name,
                       "offerType": "BASE_GAME", "country": country,
                       "locale": "en-US", "limit": 40, "facets": "none"})
    if not search or not isinstance(search.get("offers"), list):
        raise EpicUnavailable("Epic 商品搜索暂时不可用")
    offer = _pick_offer(game_name, search["offers"])
    result = {
        "appid": appid, "steam_name": game_name, "country": country,
        "matched": bool(offer), "fetched_at": datetime.now(timezone.utc).isoformat(),
        "provider": "EGData（独立的 Epic 商店数据服务）",
        "offer": None, "price": None, "community_reviews": [],
        "community_review_total": 0, "critic_reviews": [],
        "critic_summary": None, "warnings": [],
    }
    if offer:
        offer_id = offer["id"]
        result["offer"] = {
            "id": offer_id, "title": str(offer.get("title") or ""),
            "store_url": _offer_url(offer),
            "egdata_url": f"https://egdata.app/offers/{offer_id}",
        }
        try:
            price = _get_json(f"offers/{offer_id}/price", {"country": country})
            p = price.get("price") if price else None
            if isinstance(p, dict) and p.get("currencyCode") in ("CNY", "USD"):
                result["price"] = {
                    "currency": p["currencyCode"],
                    "current_minor": max(0, int(p["discountPrice"])),
                    "original_minor": max(0, int(p["originalPrice"])),
                    "discount_percent": max(0, min(100, int(p.get("discount") or 0))),
                    "updated_at": str(price.get("updatedAt") or ""),
                }
        except (EpicUnavailable, KeyError, TypeError, ValueError):
            result["warnings"].append("该地区的 Epic 价格暂不可用")

        try:
            reviews = _get_json(f"offers/{offer_id}/reviews", {"limit": 5})
            if reviews and isinstance(reviews.get("elements"), list):
                result["community_review_total"] = max(0, int(reviews.get("total") or 0))
                result["community_reviews"] = [{
                    "title": _excerpt(item.get("title"), 100),
                    "text": _excerpt(item.get("content"), 220),
                    "rating": item.get("rating") if isinstance(item.get("rating"), (int, float)) else None,
                    "recommended": item.get("recommended"),
                    "verified": bool(item.get("verified")),
                    "created_at": str(item.get("createdAt") or ""),
                } for item in reviews["elements"][:5] if isinstance(item, dict)]
        except (EpicUnavailable, TypeError, ValueError):
            result["warnings"].append("EGData 社区评论暂不可用")

        try:
            ratings = _get_json(f"offers/{offer_id}/ratings")
            if ratings and isinstance(ratings.get("reviews"), list):
                result["critic_summary"] = {
                    "average": ratings.get("criticAverage"),
                    "recommend_percent": ratings.get("recommendPercentage"),
                    "source_url": _safe_url(ratings.get("url")),
                }
                result["critic_reviews"] = [{
                    "outlet": _excerpt(item.get("outlet"), 80),
                    "author": _excerpt(item.get("author"), 80),
                    "text": _excerpt(item.get("body"), 100),
                    "score": ({"earned": item["score"].get("earnedScore"),
                               "total": item["score"].get("totalScore")}
                              if isinstance(item.get("score"), dict) else None),
                    "url": _safe_url(item.get("url")),
                } for item in ratings["reviews"][:3] if isinstance(item, dict)]
        except EpicUnavailable:
            result["warnings"].append("OpenCritic 媒体短评暂不可用")

    with _lock:
        _cache[key] = (time.monotonic(), result)
    return result
