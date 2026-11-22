"""Shared, case-insensitive game-name search terms."""

import re


ALIASES = {
    "cs2": "counter strike 2",
}


def normalize_text(value):
    return re.sub(r"[^\w]+", " ", str(value or "").casefold()).strip()


def game_query(value):
    term = normalize_text(value)
    return ALIASES.get(term, term)
