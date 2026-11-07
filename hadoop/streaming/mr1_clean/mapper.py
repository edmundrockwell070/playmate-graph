#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MR1 Mapper —— 原始游戏 JSON 清洗与字段规范化

输入：每行一条原始 JSON（kg_games.jsonl）
输出：<appid>\t<23 列 TSV>
  列序：name developers publishers genres categories tags
        release_year price_usd is_free metacritic owners_low owners_high
        positive negative review_total positive_rate ccu avg_forever dlc_count
        plat_win plat_mac plat_linux coop multiplayer

说明：
  - 多值字段用 | 连接，方便 Hive 侧 split(field,'\\|') 展开
  - key 用 appid，保证 reducer 端能按游戏聚合去重（同一 appid 可能来自多个标签枚举）
  - 计数器上报脏数据，可在 Hadoop Job 页面直接看到清洗率
"""
import json
import re
import sys

try:
    sys.stdout.reconfigure(newline="\n", encoding="utf-8")
except Exception:
    pass


def counter(group, name, amount=1):
    """Hadoop Streaming 计数器协议：写 stderr，Job UI 可见"""
    sys.stderr.write(f"reporter:counter:{group},{name},{amount}\n")


MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

COOP_KW = ("co-op", "coop", "shared/split screen co-op")
MP_KW = ("multi-player", "multiplayer", "online pvp", "pvp",
         "cross-platform multiplayer")


def clean_str(s, maxlen=200):
    if s is None:
        return ""
    s = str(s).replace("\t", " ").replace("\n", " ").replace("\r", " ").strip()
    return s[:maxlen]


def parse_year(release):
    """'Oct 22, 2026' / '2026' / 'Q1 2026' / 'Coming soon' -> 年份或空串"""
    if not release:
        return ""
    m = re.search(r"(19|20)\d{2}", str(release))
    return m.group(0) if m else ""


def parse_price(price, is_free):
    if is_free:
        return 0.0
    if not price:
        return ""
    m = re.search(r"([\d.]+)", str(price).replace(",", ""))
    return float(m.group(1)) if m else ""


def parse_owners(owners):
    """'0 .. 20,000' -> (0, 20000)"""
    if not owners:
        return "", ""
    m = re.search(r"([\d,]+)\s*\.\.\s*([\d,]+)", str(owners))
    if not m:
        return "", ""
    return int(m.group(1).replace(",", "")), int(m.group(2).replace(",", ""))


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line or line.startswith("#"):
            continue

        try:
            r = json.loads(line)
        except Exception:
            counter("MR1", "bad_json")
            continue

        appid = str(r.get("appid", "")).strip()
        if not appid.isdigit():
            counter("MR1", "bad_appid")
            continue

        name = clean_str(r.get("name"))
        if not name:
            counter("MR1", "missing_name")
            continue

        # 只保留真正的游戏，过滤 demo / dlc / 硬件等噪声
        if str(r.get("type", "game")).lower() not in ("game", ""):
            counter("MR1", "non_game_type")
            continue

        tags = [clean_str(t, 60) for t in (r.get("tags") or []) if t]
        tags = list(dict.fromkeys(tags))[:20]      # 去重 + 截断（Steam 最多 20 个）
        if not tags:
            counter("MR1", "no_tags")
            continue                                # 无标签对图谱无贡献

        devs = [clean_str(d, 80) for d in (r.get("developers") or []) if d]
        pubs = [clean_str(p, 80) for p in (r.get("publishers") or []) if p]
        genres = [clean_str(g, 40) for g in (r.get("genres") or []) if g]
        cats = [clean_str(c, 60) for c in (r.get("categories") or []) if c]

        cat_low = [c.lower() for c in cats]
        coop = int(any(k in c for c in cat_low for k in COOP_KW))
        mp = int(any(k in c for c in cat_low for k in MP_KW))

        pos = int(r.get("positive") or 0)
        neg = int(r.get("negative") or 0)
        total = pos + neg
        rate = round(pos / total, 4) if total else ""

        owners_low, owners_high = parse_owners(r.get("owners"))
        plats = r.get("platforms") or {}

        row = [
            name,
            "|".join(devs),
            "|".join(pubs),
            "|".join(genres),
            "|".join(cats),
            "|".join(tags),
            parse_year(r.get("release")),
            parse_price(r.get("price"), r.get("is_free")),
            int(bool(r.get("is_free"))),
            r.get("metacritic") if r.get("metacritic") else "",
            owners_low,
            owners_high,
            pos,
            neg,
            total,
            rate,
            int(r.get("ccu") or 0),
            int(r.get("avg_forever") or 0),
            int(r.get("dlc_count") or 0),
            int(bool(plats.get("windows"))),
            int(bool(plats.get("mac"))),
            int(bool(plats.get("linux"))),
            coop,
            mp,
        ]

        sys.stdout.write(appid + "\t" + "\t".join(str(c) for c in row) + "\n")


if __name__ == "__main__":
    main()
