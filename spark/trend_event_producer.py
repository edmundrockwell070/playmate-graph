"""Poll Steam's public concurrent-player endpoint and write completed sweeps."""

import argparse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "backend"))

from data_source import LocalSource
from spark_trending import DEFAULT_ROOT, SOURCE, publish_json

STEAM_URL = "https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/"
REQUEST_GAP = 1.0
BRIDGE = PROJECT / "backend/review_http_bridge.py"


class SteamRateLimit(Exception):
    def __init__(self, retry_after):
        super().__init__("Steam HTTP 429")
        self.retry_after = retry_after


class SteamTransportUnavailable(Exception):
    pass


def retry_seconds(value, interval):
    try:
        delay = int(value)
    except (TypeError, ValueError):
        try:
            stamp = parsedate_to_datetime(value)
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            delay = (stamp - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            delay = 0
    return max(interval, delay)


def valid_appid(appid):
    return (appid.isascii() and appid.isdecimal() and len(appid) <= 10
            and 0 < int(appid) <= 0xFFFFFFFF and str(int(appid)) == appid)


def choose_games(games, explicit, limit):
    if explicit:
        ids = list(dict.fromkeys(value.strip() for value in explicit.split(",")))
        if any(not valid_appid(appid) for appid in ids):
            raise ValueError("Use comma-separated Steam AppIDs.")
        if len(ids) > 50:
            raise ValueError("At most 50 games can be monitored.")
        return ids
    eligible = ((appid, game) for appid, game in games.items() if valid_appid(appid))
    # Historical CCU only chooses which titles to monitor; it never enters the leaderboard.
    return [appid for appid, _ in sorted(
        eligible, key=lambda item: (-int(item[1].get("ccu") or 0),
                                    -int(item[1].get("review_total") or 0), int(item[0]))
    )[:limit]]


class SteamPlayers:
    def __init__(self):
        self.proxy = os.environ.get("PLAYMATE_STEAM_PLAYERS_PROXY")
        self.windows_python = os.environ.get("PLAYMATE_STEAM_PLAYERS_WINDOWS_PYTHON")
        self.bridge_code = BRIDGE.read_text(encoding="utf-8") if self.windows_python else None
        self.opener = (build_opener(ProxyHandler({"http": self.proxy, "https": self.proxy}))
                       if self.proxy else build_opener())

    def fetch(self, appid):
        if self.windows_python:
            result = subprocess.run(
                [self.windows_python, "-X", "utf8", "-c", self.bridge_code],
                input=json.dumps({"url": STEAM_URL, "params": {"appid": appid}, "proxy": self.proxy}),
                capture_output=True, encoding="utf-8", check=True, timeout=24,
            )
            payload = json.loads(result.stdout)
            status = payload["status"]
            if status == 429:
                raise SteamRateLimit(payload.get("headers", {}).get("Retry-After"))
            if status == 0:
                raise SteamTransportUnavailable(str(payload.get("network_error", "network error")))
            if 500 <= status < 600:
                raise SteamTransportUnavailable(f"HTTP {status}")
            if status != 200:
                raise ValueError(f"Steam HTTP {status}")
            data = payload["body"]
        else:
            request = Request(STEAM_URL + "?" + urlencode({"appid": appid}),
                              headers={"User-Agent": "PlayMate-Graph/Steam-Player-Counts"})
            try:
                with self.opener.open(request, timeout=10) as response:
                    data = json.loads(response.read(8192))
            except HTTPError as exc:
                try:
                    if exc.code == 429:
                        raise SteamRateLimit(exc.headers.get("Retry-After")) from None
                    if 500 <= exc.code < 600:
                        raise SteamTransportUnavailable(f"HTTP {exc.code}") from None
                    raise ValueError(f"Steam HTTP {exc.code}") from None
                finally:
                    exc.close()
        payload = data.get("response") if isinstance(data, dict) else None
        players = payload.get("player_count") if isinstance(payload, dict) else None
        if (type(players) is not int or players < 0
                or type(payload.get("result")) is not int or payload["result"] != 1):
            raise ValueError("Steam did not report a player count")
        return players


def collect_sweep(appids, client, interval):
    samples = []
    cooldown = None
    transient_errors = (SteamTransportUnavailable, OSError, subprocess.SubprocessError)
    consecutive_failures = 0
    for index, appid in enumerate(appids):
        if index:
            time.sleep(REQUEST_GAP)
        try:
            try:
                players = client.fetch(appid)
            except transient_errors:
                time.sleep(2)
                players = client.fetch(appid)
        except SteamRateLimit as exc:
            cooldown = retry_seconds(exc.retry_after, interval)
            print(f"[steam] HTTP 429; next poll in at least {cooldown:.0f}s", flush=True)
            break
        except transient_errors as exc:
            detail = str(exc) if isinstance(exc, SteamTransportUnavailable) else type(exc).__name__
            print(f"[steam] AppID {appid}: connection failed ({detail})", flush=True)
            consecutive_failures += 1
            if consecutive_failures >= 3:
                print("[steam] Ending this sweep after three consecutive connection failures.", flush=True)
                break
        except (ValueError, KeyError, TypeError) as exc:
            # A failed request has no observation. Steam returning zero is a valid count.
            detail = str(exc) if type(exc) is ValueError and str(exc).startswith("Steam ") else type(exc).__name__
            print(f"[steam] AppID {appid}: {detail}", flush=True)
            consecutive_failures = 0
        else:
            samples.append({"appid": appid, "players": players, "observed_at": int(time.time())})
            consecutive_failures = 0
    batch_epoch = time.time_ns() // 1_000_000
    payload = {"source": SOURCE, "batch_epoch": batch_epoch,
               "scope": ",".join(sorted(appids, key=int)), "interval_seconds": interval,
               "scheduled_games": len(appids), "samples": samples}
    if cooldown is not None:
        payload["retry_not_before"] = batch_epoch / 1000 + cooldown
    return payload, cooldown


def finish_saved_cooldown(directory):
    latest = max(directory.glob("players-*.jsonl"), default=None)
    if latest is None:
        return
    try:
        payload = json.loads(latest.read_text(encoding="utf-8"))
        remaining = float(payload.get("retry_not_before", 0)) - time.time()
    except (OSError, ValueError, TypeError):
        return
    if remaining > 0:
        print(f"[steam] Resuming saved cooldown for {remaining:.0f}s.", flush=True)
        time.sleep(remaining)


def main():
    parser = argparse.ArgumentParser(description="Collect Steam online player counts on a schedule")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--batches", type=int, default=0, help="0 runs until stopped")
    parser.add_argument("--interval", type=int, default=300, help="target polling interval in seconds")
    parser.add_argument("--games-limit", type=int, default=30)
    parser.add_argument("--appids", help="explicit comma-separated AppIDs")
    args = parser.parse_args()
    if not 0 <= args.batches <= 720 or not 60 <= args.interval <= 86400 or not 1 <= args.games_limit <= 50:
        parser.error("Use 0–720 batches, a 60–86400 second interval and 1–50 monitored games.")
    try:
        appids = choose_games({} if args.appids else LocalSource().games, args.appids, args.games_limit)
    except ValueError as exc:
        parser.error(str(exc))
    if not appids:
        parser.error("The game catalog is empty.")
    client = SteamPlayers()
    directory = args.root / "polls"
    finish_saved_cooldown(directory)
    print(f"[steam] Monitoring {len(appids)} AppIDs every {args.interval}s.", flush=True)
    batch = 0
    while not args.batches or batch < args.batches:
        started = time.monotonic()
        payload, cooldown = collect_sweep(appids, client, args.interval)
        target = directory / f"players-{payload['batch_epoch']:013d}.jsonl"
        publish_json(target, payload)
        batch += 1
        print(f"[steam] {target.name}: {len(payload['samples'])}/{len(appids)} counts received.", flush=True)
        if not args.batches or batch < args.batches:
            delay = cooldown if cooldown is not None else args.interval - (time.monotonic() - started)
            time.sleep(max(REQUEST_GAP, delay))


if __name__ == "__main__":
    main()
