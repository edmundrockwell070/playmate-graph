"""
Steam 游戏知识图谱 —— 大规模扩充采集
- 覆盖 30 个品类标签，每标签采集 N 款
- 断点续传：state.json 记录进度，中断可继续
- 增量合并：与已有 CSV 合并去重
- 输出: kg_games_raw.json（原始明细）、kg_nodes.csv / kg_edges.csv / kg_games.csv

用法:
  python steam_kg_expand.py                # 默认每标签 150 款
  python steam_kg_expand.py --per-tag 300  # 自定义
"""
import sys, io, os, re, json, time, csv, random
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from bs4 import BeautifulSoup

RAW_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "raw")
PROXY = {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
COOKIES = {"birthtime": "628448401", "lastagecheckage": "1-0-1990",
           "wants_mature_content": "1", "Steam_Language": "english"}

S = requests.Session()
S.proxies = PROXY
S.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
S.mount("https://", HTTPAdapter(max_retries=Retry(
    total=3, backoff_factor=1.2, status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["GET"])))

# 30 个覆盖全品类的种子标签
SEED_TAGS = {
    19: "Action", 21: "Adventure", 122: "RPG", 9: "Strategy", 599: "Simulation",
    492: "Indie", 597: "Casual", 699: "Racing", 701: "Sports", 113: "Free to Play",
    128: "Massively Multiplayer", 493: "Early Access", 1667: "Horror",
    1664: "Puzzle", 1625: "Platformer", 1774: "Shooter", 1695: "Open World",
    1662: "Survival", 3799: "Visual Novel", 1677: "Turn-Based",
    1666: "Card Game", 1716: "Roguelike", 3810: "Sandbox",
    3964: "Pixel Graphics", 4085: "Anime", 1742: "Story Rich",
    4166: "Atmospheric", 1685: "Co-op", 3859: "Multiplayer", 4182: "Singleplayer",
}

STATE = os.path.join(RAW_DIR, ".steam-expand-state.json")
RAW = os.path.join(RAW_DIR, "kg_games_raw.json")

def log(*a): print(*a, flush=True)

def load_state():
    if os.path.exists(STATE):
        try: return json.load(open(STATE, encoding="utf-8"))
        except Exception: pass
    return {"done_tags": {}, "appids": {}, "phase": "list"}

def save_state(st):
    json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

def load_raw():
    if os.path.exists(RAW):
        try: return {r["appid"]: r for r in json.load(open(RAW, encoding="utf-8"))}
        except Exception: pass
    return {}

def save_raw(d):
    tmp = RAW + ".tmp"
    json.dump(list(d.values()), open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, RAW)

# ---------------- STEP 1: 枚举 ----------------
def seed_from_existing(st):
    """把已有 kg_games.csv 中的 appid 合并进 state，避免重复采集浪费"""
    p = os.path.join(RAW_DIR, "kg_games.csv")
    if not os.path.exists(p):
        return 0
    added = 0
    try:
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            a = str(r.get("appid", "")).strip()
            if a and a not in st["appids"]:
                st["appids"][a] = r.get("name", "")
                added += 1
    except Exception as e:
        log(f"  (seed 跳过: {e})")
    return added


def enumerate_games(per_tag):
    st = load_state()
    seeded = seed_from_existing(st)
    if seeded:
        log(f"  已从旧 kg_games.csv 合并 {seeded} 个 appid")
        save_state(st)
    log("=" * 76); log("STEP 1  按 30 个品类标签枚举游戏"); log("=" * 76)
    for tid, tname in SEED_TAGS.items():
        if st["done_tags"].get(str(tid), 0) >= per_tag:
            log(f"  [{tname}] 已完成 {st['done_tags'][str(tid)]}，跳过")
            continue
        before = len(st["appids"])
        for start in range(0, per_tag, 25):
            url = (f"https://store.steampowered.com/search/results/?query&start={start}"
                   f"&count=25&tags={tid}&infinite=1&cc=US&l=english")
            try:
                j = S.get(url, timeout=45).json()
                block = j.get("results_html", "")
                ids = re.findall(r'data-ds-appid="(\d+)"', block)
                names = re.findall(r'class="title">([^<]+)</span>', block)
                for a, n in zip(ids, names):
                    if a not in st["appids"]:
                        st["appids"][a] = n
                if start == 0:
                    log(f"  [{tname}] 全站 total={j.get('total_count'):,}")
                if not ids:
                    break
            except Exception as e:
                log(f"  [{tname}] start={start} ERR {type(e).__name__}")
                time.sleep(3)
            time.sleep(0.55)
        st["done_tags"][str(tid)] = per_tag
        save_state(st)
        log(f"  [{tname}] 累计唯一 appid = {len(st['appids'])} (+{len(st['appids'])-before})")
    log(f"  => 枚举完成，共 {len(st['appids'])} 个 appid")

# ---------------- STEP 2: appdetails ----------------
def fetch_details():
    st = load_state()
    raw = load_raw()
    appids = list(st["appids"].keys())
    todo = [a for a in appids if a not in raw]
    log("\n" + "=" * 76); log(f"STEP 2  appdetails 抓取详情（待处理 {len(todo)} / 总 {len(appids)}）"); log("=" * 76)
    ok = fail = 0
    for i, appid in enumerate(todo, 1):
        try:
            j = S.get(f"https://store.steampowered.com/api/appdetails?appids={appid}&l=english&cc=US",
                      timeout=45).json()
            d = j.get(str(appid), {})
            if not d.get("success"):
                fail += 1
            else:
                g = d["data"]
                if g.get("type") != "game":
                    fail += 1
                else:
                    raw[appid] = {
                        "appid": appid, "name": g.get("name"), "type": g.get("type"),
                        "developers": g.get("developers") or [],
                        "publishers": g.get("publishers") or [],
                        "genres": [x["description"] for x in g.get("genres", [])],
                        "categories": [x["description"] for x in g.get("categories", [])],
                        "release": (g.get("release_date") or {}).get("date"),
                        "is_free": g.get("is_free"),
                        "price": (g.get("price_overview") or {}).get("final_formatted"),
                        "initial_price": (g.get("price_overview") or {}).get("initial_formatted"),
                        "discount": (g.get("price_overview") or {}).get("discount_percent"),
                        "metacritic": (g.get("metacritic") or {}).get("score"),
                        "platforms": g.get("platforms") or {},
                        "dlc_count": len(g.get("dlc", [])),
                        "recommendations": (g.get("recommendations") or {}).get("total"),
                        "short_desc": g.get("short_description", "")[:220],
                        "header_image": g.get("header_image", ""),
                        "tags": [],
                    }
                    ok += 1
        except Exception:
            fail += 1
        if i % 100 == 0:
            log(f"  ... {i}/{len(todo)}  成功{ok} 失败{fail}  累计库={len(raw)}")
            save_raw(raw)
        time.sleep(0.95)
    save_raw(raw)
    log(f"  => 详情完成：新增 {ok}，失败 {fail}，总库 {len(raw)}")

# ---------------- STEP 3: 社区标签 ----------------
def fetch_tags():
    raw = load_raw()
    todo = [a for a, r in raw.items() if not r.get("tags")]
    log("\n" + "=" * 76); log(f"STEP 3  社区标签（待补 {len(todo)}）"); log("=" * 76)
    ok = 0
    for i, appid in enumerate(todo, 1):
        try:
            r = S.get(f"https://store.steampowered.com/app/{appid}/?cc=US&l=english",
                      cookies=COOKIES, timeout=45)
            soup = BeautifulSoup(r.text, "html.parser")
            tags = [a.get_text(strip=True) for a in soup.select("a.app_tag")]
            if tags:
                raw[appid]["tags"] = tags
                ok += 1
            else:
                raw[appid]["tags"] = []
        except Exception:
            raw[appid]["tags"] = []
        if i % 100 == 0:
            log(f"  ... {i}/{len(todo)}  成功{ok}")
            save_raw(raw)
        time.sleep(0.6)
    save_raw(raw)
    with_tags = sum(1 for r in raw.values() if r.get("tags"))
    log(f"  => 有标签 {with_tags}/{len(raw)}  ({with_tags/max(len(raw),1):.1%})")

# ---------------- STEP 4: SteamSpy ----------------
def fetch_spy():
    raw = load_raw()
    todo = [a for a, r in raw.items() if r.get("owners") is None]
    log("\n" + "=" * 76); log(f"STEP 4  SteamSpy 补充（待补 {len(todo)}）"); log("=" * 76)
    ok = 0
    for i, appid in enumerate(todo, 1):
        try:
            j = S.get(f"https://steamspy.com/api.php?request=appdetails&appid={appid}", timeout=45).json()
            raw[appid].update({
                "owners": j.get("owners"), "positive": j.get("positive"),
                "negative": j.get("negative"), "ccu": j.get("ccu"),
                "avg_forever": j.get("average_forever"), "median_forever": j.get("median_forever"),
                "spy_tags": list((j.get("tags") or {}).keys()),
            })
            if not raw[appid].get("tags"):
                raw[appid]["tags"] = raw[appid]["spy_tags"]
            ok += 1
        except Exception:
            raw[appid]["owners"] = None
        if i % 150 == 0:
            log(f"  ... {i}/{len(todo)}")
            save_raw(raw)
        time.sleep(0.55)
    save_raw(raw)
    log(f"  => SteamSpy 完成 {ok}/{len(todo)}")

# ---------------- STEP 5: 建图 ----------------
def build_graph():
    raw = load_raw()
    games = [r for r in raw.values() if r.get("name")]
    log("\n" + "=" * 76); log(f"STEP 5  构建知识图谱（{len(games)} 款游戏）"); log("=" * 76)

    nodes, edges = {}, []
    def add_node(nid, ntype, name, **attrs):
        if nid not in nodes:
            nodes[nid] = {"id": nid, "type": ntype, "name": name, **attrs}
    def add_edge(s, o, rel, weight="", evidence=""):
        edges.append({"source": s, "relation": rel, "target": o,
                      "source_type": nodes.get(s, {}).get("type"),
                      "target_type": nodes.get(o, {}).get("type"),
                      "weight": weight, "evidence": evidence})

    for r in games:
        gid = f"game:{r['appid']}"
        add_node(gid, "Game", r["name"], release=r.get("release"), price=r.get("price"),
                 metacritic=r.get("metacritic"), owners=r.get("owners"),
                 positive=r.get("positive"), negative=r.get("negative"),
                 ccu=r.get("ccu"), avg_forever=r.get("avg_forever"))
        for d in r.get("developers", []):
            add_node(f"dev:{d}", "Developer", d); add_edge(gid, f"dev:{d}", "developed_by")
        for p in r.get("publishers", []):
            add_node(f"pub:{p}", "Publisher", p); add_edge(gid, f"pub:{p}", "published_by")
        for g in r.get("genres", []):
            add_node(f"genre:{g}", "Genre", g); add_edge(gid, f"genre:{g}", "has_genre")
        for t in r.get("tags", []):
            add_node(f"tag:{t}", "Tag", t); add_edge(gid, f"tag:{t}", "has_tag")
        for c in r.get("categories", []):
            if c in ("Single-player", "Multi-player", "Co-op", "Online Co-op",
                     "Online PvP", "PvP", "Cross-Platform Multiplayer",
                     "Local Co-op", "Local Multiplayer", "MMO"):
                add_node(f"cat:{c}", "Category", c); add_edge(gid, f"cat:{c}", "has_category")
        plat = r.get("platforms") or {}
        for k, label in [("windows", "Windows"), ("mac", "macOS"), ("linux", "Linux")]:
            if plat.get(k):
                add_node(f"platform:{label}", "Platform", label)
                add_edge(gid, f"platform:{label}", "on_platform")

    # 标签共现
    log("  ... 计算标签共现")
    from collections import Counter
    cooc = Counter()
    for r in games:
        ts = sorted(set(r.get("tags", [])))
        for i in range(len(ts)):
            for j in range(i + 1, len(ts)):
                cooc[(ts[i], ts[j])] += 1
    MIN_CO = max(3, len(games) // 100)
    for (a, b), c in cooc.items():
        if c >= MIN_CO:
            add_edge(f"tag:{a}", f"tag:{b}", "co_occurs_with", weight=c)

    # 游戏相似：每个游戏只保留 Top-K 最相似（KNN 风格，防边数爆炸）
    log("  ... 计算游戏相似边 (Top-K)")
    tag_sets = {r["appid"]: set(r.get("tags", [])) for r in games}
    ordered = [r for r in games if len(tag_sets[r["appid"]]) >= 5]
    TOPK = 15
    MIN_COMMON = 8
    sim_cnt = 0
    for i, r1 in enumerate(ordered):
        s1 = tag_sets[r1["appid"]]
        cand = []
        for r2 in ordered:
            if r2["appid"] == r1["appid"]:
                continue
            common = s1 & tag_sets[r2["appid"]]
            if len(common) >= MIN_COMMON:
                jac = len(common) / len(s1 | tag_sets[r2["appid"]])
                cand.append((jac, len(common), r2["appid"], common))
        cand.sort(key=lambda x: (-x[0], -x[1]))
        for jac, cn, aid, common in cand[:TOPK]:
            add_edge(f"game:{r1['appid']}", f"game:{aid}", "similar_to",
                     weight=cn, evidence="|".join(sorted(common)[:6]))
            sim_cnt += 1
        if i % 500 == 0 and i:
            log(f"     ... {i}/{len(ordered)} 相似边={sim_cnt}")

    ntype = Counter(n["type"] for n in nodes.values())
    rtype = Counter(e["relation"] for e in edges)
    log(f"  => 节点 {len(nodes)}  边 {len(edges)}")
    log(f"     节点类型: {dict(ntype)}")
    log(f"     关系类型: {dict(rtype)}")

    # 导出
    log("\n" + "=" * 76); log("STEP 6  导出 CSV"); log("=" * 76)
    with open(os.path.join(RAW_DIR, "kg_nodes.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["id", "type", "name", "release", "price",
                                          "metacritic", "owners", "positive", "negative",
                                          "ccu", "avg_forever"], extrasaction="ignore")
        w.writeheader()
        for n in nodes.values(): w.writerow(n)

    with open(os.path.join(RAW_DIR, "kg_edges.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["source", "relation", "target",
                                          "source_type", "target_type", "weight", "evidence"],
                           extrasaction="ignore")
        w.writeheader()
        for e in edges: w.writerow(e)

    with open(os.path.join(RAW_DIR, "kg_games.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["appid","name","developers","publishers","genres","categories","tags",
                    "release","price","metacritic","owners","positive","negative","ccu",
                    "avg_forever","dlc_count","short_desc"])
        for r in games:
            w.writerow([r["appid"], r.get("name"), "|".join(r.get("developers", [])),
                        "|".join(r.get("publishers", [])), "|".join(r.get("genres", [])),
                        "|".join(r.get("categories", [])), "|".join(r.get("tags", [])),
                        r.get("release"), r.get("price"), r.get("metacritic"),
                        r.get("owners"), r.get("positive"), r.get("negative"),
                        r.get("ccu"), r.get("avg_forever"), r.get("dlc_count"),
                        (r.get("short_desc") or "").replace("\n", " ")])

    stats = {
        "games": len(games), "nodes": len(nodes), "edges": len(edges),
        "node_types": dict(ntype), "relation_types": dict(rtype),
        "tag_cooccurrence_pairs": len(cooc),
        "avg_tags_per_game": round(sum(len(r.get("tags", [])) for r in games) / max(len(games), 1), 2),
        "genres_covered": len([n for n in nodes.values() if n["type"] == "Genre"]),
        "tags_covered": len([n for n in nodes.values() if n["type"] == "Tag"]),
    }
    json.dump(stats, open(os.path.join(RAW_DIR, "kg_stats.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    log(f"  kg_nodes.csv / kg_edges.csv / kg_games.csv / kg_stats.json 已更新")
    log(json.dumps(stats, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    per_tag = 150
    for a in sys.argv[1:]:
        if a.startswith("--per-tag"):
            per_tag = int(a.split("=")[1]) if "=" in a else 150
    log(f"每标签目标: {per_tag} 款，种子标签 {len(SEED_TAGS)} 个")
    t0 = time.time()
    enumerate_games(per_tag)
    fetch_details()
    fetch_tags()
    fetch_spy()
    build_graph()
    log(f"\n总耗时 {time.time()-t0:.0f} 秒")
