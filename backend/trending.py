"""Bounded, deterministic simulated event stream for a rolling heat board.

The catalog's CCU and review counts are historical seed weights. Every view,
wishlist and play count produced here is synthetic; no live player telemetry is
read or implied.
"""

from collections import deque
from datetime import datetime, timezone
import math
import threading
import time


TICK_SECONDS = 5
WINDOW_TICKS = 12
_board = None
_board_lock = threading.Lock()


def _positive_int(value):
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _mix(value):
    value &= 0xFFFFFFFF
    value ^= value >> 16
    value = (value * 0x7FEB352D) & 0xFFFFFFFF
    value ^= value >> 15
    value = (value * 0x846CA68B) & 0xFFFFFFFF
    return value ^ (value >> 16)


def simulated_counts(game, tick):
    """One deterministic synthetic activity bucket, shared with the Spark producer."""
    seed = _mix(int(game["appid"]) * 0x9E3779B1 + tick * 0x85EBCA77)
    a, b, c = _mix(seed + 1), _mix(seed + 2), _mix(seed + 3)
    views = max(1, round(game["baseline"] * (.64 + (a % 1000) / 1400)))
    wishlists = round(views * (.07 + (b % 100) / 900))
    plays = round(views * (.18 + (c % 100) / 420))
    if c % 12000 == 0:
        views += 15 + a % 25
        plays += 7 + b % 14
    return views, wishlists, plays


class SimulatedTrendBoard:
    def __init__(self, games):
        self.games = []
        max_ccu = max((_positive_int(g.get("ccu")) for g in games.values()), default=1)
        max_reviews = max((_positive_int(g.get("review_total")) for g in games.values()), default=1)
        for appid, game in games.items():
            if not str(appid).isascii() or not str(appid).isdigit():
                continue
            ccu = _positive_int(game.get("ccu"))
            reviews = _positive_int(game.get("review_total"))
            baseline = (1.5 + 9 * math.log1p(ccu) / max(1, math.log1p(max_ccu))
                        + 3 * math.log1p(reviews) / max(1, math.log1p(max_reviews)))
            self.games.append({"appid": str(appid), "name": str(game.get("name") or ""),
                               "baseline_ccu": ccu, "baseline": baseline})
        self._totals = {g["appid"]: [0, 0, 0] for g in self.games}
        self._buckets = deque()
        self._latest_tick = None
        self._ranks = {}
        self._previous_ranks = {}
        self._lock = threading.Lock()

    @staticmethod
    def _score(counts):
        return counts[0] + counts[1] * 3 + counts[2] * 5

    def _rank(self):
        ordered = sorted(self.games,
                         key=lambda g: (-self._score(self._totals[g["appid"]]),
                                        -g["baseline_ccu"], g["appid"]))
        return {g["appid"]: i + 1 for i, g in enumerate(ordered)}

    def _tick(self, tick):
        bucket = {}
        for game in self.games:
            appid = game["appid"]
            counts = simulated_counts(game, tick)
            bucket[appid] = counts
            total = self._totals[appid]
            for i in range(3):
                total[i] += counts[i]
        self._buckets.append((tick, bucket))
        if len(self._buckets) > WINDOW_TICKS:
            _, expired = self._buckets.popleft()
            for appid, counts in expired.items():
                total = self._totals[appid]
                for i in range(3):
                    total[i] -= counts[i]
        self._previous_ranks = self._ranks
        self._ranks = self._rank()
        self._latest_tick = tick

    def _reset(self):
        self._totals = {g["appid"]: [0, 0, 0] for g in self.games}
        self._buckets.clear()
        self._latest_tick = None
        self._ranks = {}
        self._previous_ranks = {}

    def snapshot(self, limit=20, now=None):
        if not 1 <= limit <= 50:
            raise ValueError("榜单数量必须为 1–50")
        tick = int((time.time() if now is None else now) // TICK_SECONDS)
        with self._lock:
            if (self._latest_tick is None or tick < self._latest_tick
                    or tick - self._latest_tick > WINDOW_TICKS):
                self._reset()
                start = tick - WINDOW_TICKS + 1
            else:
                start = self._latest_tick + 1
            for current in range(start, tick + 1):
                self._tick(current)
            leaders = sorted(self.games, key=lambda g: self._ranks[g["appid"]])[:limit]
            items = []
            for game in leaders:
                appid = game["appid"]
                views, wishlists, plays = self._totals[appid]
                history = [self._score(bucket[appid]) for _, bucket in self._buckets]
                previous = self._previous_ranks.get(appid)
                items.append({
                    "rank": self._ranks[appid], "previous_rank": previous,
                    "rank_change": (previous - self._ranks[appid]) if previous else 0,
                    "appid": appid, "name": game["name"],
                    "heat": self._score((views, wishlists, plays)),
                    "simulated_views": views, "simulated_wishlists": wishlists,
                    "simulated_plays": plays, "trend": history,
                    "baseline_ccu": game["baseline_ccu"],
                })
            return {
                "simulation": True,
                "as_of": datetime.fromtimestamp(tick * TICK_SECONDS, timezone.utc).isoformat(),
                "tick_seconds": TICK_SECONDS,
                "window_seconds": TICK_SECONDS * WINDOW_TICKS,
                "covered_games": len(self.games),
                "simulated_events": sum(sum(total) for total in self._totals.values()),
                "score_weights": {"view": 1, "wishlist": 3, "play": 5},
                "items": items,
            }


def get_board(games):
    global _board
    if _board is None:
        with _board_lock:
            if _board is None:
                _board = SimulatedTrendBoard(games)
    return _board
