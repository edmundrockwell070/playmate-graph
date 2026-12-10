"""Offline game-title search across catalog names, Chinese titles and nicknames."""
from functools import lru_cache
from pathlib import Path
import re
import unicodedata

with Path(__file__).with_name("game_titles_zh.tsv").open(encoding="utf-8") as stream:
    LOCALIZED_NAMES = {}
    for line in stream:
        appid, *names = line.rstrip("\n").split("\t")
        LOCALIZED_NAMES[appid] = tuple(names)


def chinese_name(appid):
    names = LOCALIZED_NAMES.get(appid)
    return names[0] if names else None


def normalize_text(value):
    value = unicodedata.normalize("NFKC", value or "").casefold()
    return re.sub(r"[\W_]+", " ", value).strip()


@lru_cache(maxsize=16384)
def search_keys(appid, name):
    return tuple(dict.fromkeys(normalize_text(title).replace(" ", "")
                               for title in (name, *LOCALIZED_NAMES.get(appid, ())) if title))


def match_rank(words, keys):
    """Exact, prefix, substring, then separated keywords within the same title."""
    if not words:
        return None
    compact = "".join(words)
    if compact in keys:
        return 0
    if any(key.startswith(compact) for key in keys):
        return 1
    if any(compact in key for key in keys):
        return 2
    if len(words) > 1 and any(all(word in key for word in words) for key in keys):
        return 3
    return None
