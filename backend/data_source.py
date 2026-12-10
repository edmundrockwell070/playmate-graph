#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
data_source.py —— 数据访问层（本地 CSV / 集群 HBase 双模式）

设计动机：
  答辩现场最怕"集群起不来、演示全废"。
  所以把数据访问抽象成统一接口：
    DATA_MODE=local  -> 直接读 MapReduce 产出的本地 TSV（无需任何服务）
    DATA_MODE=hbase  -> 走 happybase 查 HBase（真实集群）
    DATA_MODE=hive   -> 走 pyhive 查 Hive（数据分析场景）

  上层 service.py 完全不需要知道数据从哪来 —— 这就是典型的
  "把环境依赖收敛到一个适配层"的工程做法。

统一返回结构（无论哪种模式）：
  GameRecord = {
    appid, name, developers, publishers, genres, categories, tags,
    release_year, price_usd, is_free, metacritic, owners_low, owners_high,
    positive, negative, review_total, positive_rate, ccu, avg_forever,
    dlc_count, coop, multiplayer
  }
"""
import csv
import json
import os
import sys
import threading
from collections import defaultdict

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# ---------------------------------------------------------------------------
# 路径解析：兼容从项目根目录或 backend 目录启动
# ---------------------------------------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.normpath(os.path.join(HERE, ".."))
OUT_DIR = os.path.join(PROJECT_ROOT, "data", "out")

DATA_MODE = os.environ.get("DATA_MODE", "local").lower()

# mr1_clean.tsv 的列顺序（共 25 列），必须与 MR1 输出严格一致
FIELDS = [
    "appid", "name", "developers", "publishers", "genres", "categories", "tags",
    "release_year", "price_usd", "is_free", "metacritic", "owners_low",
    "owners_high", "positive", "negative", "review_total", "positive_rate",
    "ccu", "avg_forever", "dlc_count",
    "plat_win", "plat_mac", "plat_linux",
    "coop", "multiplayer",
]


def _to_int(v, default=0):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _to_float(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _split(v):
    return [x for x in str(v or "").split("|") if x]


# ---------------------------------------------------------------------------
# 本地模式：读 MR1 清洗产物
# ---------------------------------------------------------------------------
class LocalSource:
    """直接读 data/out/mr1_clean.tsv，零外部依赖"""
    mode = "local"

    def __init__(self):
        self.games = {}
        self.tag_index = defaultdict(list)      # tag -> [appid]
        self.name_index = {}                    # lowercase name -> appid
        self.similar = defaultdict(list)        # appid -> [(nb, common, jac)]
        self.tag_df = {}                        # tag -> df
        self.rules = []                         # 关联规则
        self._load()

    def _load(self):
        clean = os.path.join(OUT_DIR, "mr1_clean.tsv")
        if not os.path.exists(clean):
            raise FileNotFoundError(
                f"未找到 {clean}\n请先运行: python hadoop/run_local.py mr1 mr2 mr3 mr4a mr4a2 mr4b mr4c")

        with open(clean, "r", encoding="utf-8") as f:
            for line in f:
                p = line.rstrip("\r\n").split("\t")
                if len(p) < len(FIELDS):
                    continue
                rec = dict(zip(FIELDS, p[:len(FIELDS)]))
                rec["tags_list"] = _split(rec["tags"])
                rec["genres_list"] = _split(rec["genres"])
                rec["categories_list"] = _split(rec["categories"])
                rec["developers_list"] = _split(rec["developers"])
                rec["publishers_list"] = _split(rec["publishers"])
                rec["price_usd"] = _to_float(rec["price_usd"])
                rec["positive_rate"] = _to_float(rec["positive_rate"])
                rec["review_total"] = _to_int(rec["review_total"])
                rec["owners_high"] = _to_int(rec["owners_high"])
                rec["coop"] = _to_int(rec["coop"])
                rec["multiplayer"] = _to_int(rec["multiplayer"])
                rec["avg_forever"] = _to_int(rec["avg_forever"])
                rec["release_year"] = rec["release_year"] or ""

                self.games[rec["appid"]] = rec
                self.name_index[rec["name"].lower()] = rec["appid"]
                for t in rec["tags_list"]:
                    self.tag_index[t].append(rec["appid"])

        # 相似度 Top-K
        topk = os.path.join(OUT_DIR, "mr4c_topk.tsv")
        if os.path.exists(topk):
            with open(topk, "r", encoding="utf-8") as f:
                for line in f:
                    p = line.rstrip("\r\n").split("\t")
                    if len(p) != 4:
                        continue
                    self.similar[p[0]].append((p[1], _to_int(p[2]), _to_float(p[3], 0.0)))

        # 标签 df
        dfp = os.path.join(OUT_DIR, "tag_counts.tsv")
        if os.path.exists(dfp):
            with open(dfp, "r", encoding="utf-8") as f:
                for line in f:
                    p = line.rstrip("\r\n").split("\t")
                    if len(p) == 2:
                        self.tag_df[p[0]] = _to_int(p[1])

        # 关联规则
        rp = os.path.join(OUT_DIR, "mr3_rules.tsv")
        if os.path.exists(rp):
            with open(rp, "r", encoding="utf-8") as f:
                for line in f:
                    p = line.rstrip("\r\n").split("\t")
                    if len(p) >= 7:
                        self.rules.append({
                            "tag_a": p[0], "tag_b": p[1],
                            "cooc": _to_int(p[2]), "support": _to_float(p[3], 0),
                            "conf_a2b": _to_float(p[4], 0),
                            "conf_b2a": _to_float(p[5], 0),
                            "lift": _to_float(p[6], 0),
                        })

        # 交互矩阵（用于组队匹配）
        self.user_games = defaultdict(set)
        ug = os.path.join(OUT_DIR, "user_game.tsv")
        if os.path.exists(ug):
            with open(ug, "r", encoding="utf-8") as f:
                for line in f:
                    p = line.rstrip("\r\n").split("\t")
                    if len(p) >= 3:
                        self.user_games[p[0]].add(p[1])

    # ---- 对外接口 ----
    def get_game(self, appid):
        return self.games.get(str(appid))

    def all_games(self):
        return list(self.games.values())

    def neighbors(self, appid, limit=15):
        out = []
        for nb, common, jac in self.similar.get(str(appid), [])[:limit]:
            g = self.games.get(nb)
            if g:
                out.append((g, common, jac))
        return out

    def by_tag(self, tag, limit=50):
        ids = self.tag_index.get(tag, [])[:limit]
        return [self.games[i] for i in ids if i in self.games]

    def top_tags(self, limit=30):
        items = sorted(self.tag_df.items(), key=lambda kv: -kv[1])[:limit]
        return [{"tag": t, "df": c} for t, c in items]

    def users(self):
        return list(self.user_games.keys())


# ---------------------------------------------------------------------------
# HBase 模式：走 happybase
# ---------------------------------------------------------------------------
class HBaseSource:
    """
    RowKey 约定与 hbase/01_create_tables.hbase 一致：
      kg_node : <type>#<id>
      kg_edge : <src>#<predicate>#<dst>
    """
    mode = "hbase"

    def __init__(self, host="localhost", port=9090):
        import happybase
        self._host = host
        self._port = port
        self._connections = threading.local()
        self._connection().tables()
        self._game_cache = {}
        # HBase 保存节点与关系；清洗字段、规则和用户交互仍由离线 TSV 提供。
        self.local = LocalSource()
        self.similar = self.local.similar
        self.rules = self.local.rules

    def _connection(self):
        import happybase
        conn = getattr(self._connections, "conn", None)
        if conn is None:
            conn = happybase.Connection(host=self._host, port=self._port, timeout=30000)
            self._connections.conn = conn
        return conn

    def _read_with_retry(self, action):
        """Reconnect once when the Thrift server has closed an idle socket."""
        from thriftpy2.transport.base import TTransportException
        for attempt in range(2):
            try:
                return action()
            except TTransportException:
                conn = getattr(self._connections, "conn", None)
                self._connections.conn = None
                if conn is not None:
                    try:
                        conn.close()
                    except TTransportException:
                        pass
                if attempt:
                    raise

    @property
    def node(self):
        return self._connection().table("kg_node")

    @property
    def edge(self):
        return self._connection().table("kg_edge")

    def _decode(self, d):
        return {k.decode() if isinstance(k, bytes) else k:
                (v.decode("utf-8", "replace") if isinstance(v, bytes) else v)
                for k, v in d.items()}

    def _row_to_game(self, rk, d):
        a = self._decode(d)
        appid = rk.split("#", 1)[-1]
        if appid in self.local.games:
            return self.local.games[appid]
        tags = _split(a.get("attr:tags", ""))
        positive = _to_int(a.get("attr:positive"))
        negative = _to_int(a.get("attr:negative"))
        return {
            "appid": appid,
            "name": a.get("info:name", ""),
            "developers": "", "publishers": "",
            "genres": a.get("attr:genres", ""),
            "categories": a.get("attr:categories", ""),
            "tags": a.get("attr:tags", ""),
            "tags_list": tags, "genres_list": _split(a.get("attr:genres", "")),
            "categories_list": _split(a.get("attr:categories", "")),
            "developers_list": [], "publishers_list": [],
            "release_year": a.get("attr:release_year", ""),
            "price_usd": _to_float(a.get("attr:price")),
            "is_free": 0, "metacritic": 0,
            "owners_low": -1, "owners_high": -1,
            "positive": positive, "negative": negative,
            "review_total": max(0, positive) + max(0, negative), "positive_rate": None,
            "ccu": 0, "avg_forever": 0, "dlc_count": 0,
            "coop": 0, "multiplayer": 0,
        }

    def get_game(self, appid):
        appid = str(appid)
        if appid in self._game_cache:
            return self._game_cache[appid]
        rk = f"game#{appid}"
        row = self._read_with_retry(lambda: self.node.row(rk.encode()))
        if not row:
            return None
        g = self._row_to_game(rk, row)
        self._game_cache[appid] = g
        return g

    def neighbors(self, appid, limit=15):
        prefix = f"game#{appid}#similar_to#".encode()
        out = []
        # Finish the Thrift scanner before issuing nested node lookups on the
        # same connection; interleaving them can invalidate the scanner/socket.
        rows = self._read_with_retry(
            lambda: list(self.edge.scan(row_prefix=prefix, limit=limit)))
        for rk, d in rows:
            a = self._decode(d)
            nb = rk.decode().split("#")[-1]
            g = self.get_game(nb)
            if g:
                out.append((g, _to_int(a.get("rel:common_tags")),
                            _to_float(a.get("rel:jaccard"), 0.0)))
        out.sort(key=lambda x: -x[2])
        return out[:limit]

    def by_tag(self, tag, limit=50):
        prefix = f"tag#{tag}#has_tag#game#".encode()
        ids = []
        for rk, _ in self._read_with_retry(
                lambda: list(self.edge.scan(row_prefix=prefix, limit=limit))):
            ids.append(rk.decode().split("#")[-1])
        return [g for g in (self.get_game(i) for i in ids) if g]

    def all_games(self):
        out = []
        rows = self._read_with_retry(
            lambda: list(self.node.scan(row_prefix=b"game#")))
        for rk, d in rows:
            out.append(self._row_to_game(rk.decode(), d))
        return out

    def top_tags(self, limit=30):
        out = []
        rows = self._read_with_retry(
            lambda: list(self.node.scan(row_prefix=b"tag#")))
        for rk, d in rows:
            a = self._decode(d)
            out.append({"tag": a.get("info:name", ""),
                        "df": _to_int(a.get("stat:degree"))})
        out.sort(key=lambda x: -x["df"])
        return out[:limit]

    def tag_df(self):
        return {t["tag"]: t["df"] for t in self.top_tags(limit=100000)}

    def users(self):
        return list(self.local.user_games.keys())

    def user_games(self, uid):
        return self.local.user_games.get(uid, set())


# ---------------------------------------------------------------------------
# 工厂
# ---------------------------------------------------------------------------
def get_source():
    if DATA_MODE == "hbase":
        host = os.environ.get("HBASE_HOST", "localhost")
        port = int(os.environ.get("HBASE_PORT", "9090"))
        try:
            src = HBaseSource(host, port)
            print(f"[data] mode=hbase {host}:{port}")
            return src
        except Exception as e:
            print(f"[data] HBase 连接失败({e})，回退到 local 模式")
    src = LocalSource()
    print(f"[data] mode=local | {len(src.games):,} 款游戏 | "
          f"{len(src.tag_index):,} 个标签 | {sum(len(v) for v in src.similar.values()):,} 条相似边")
    return src
