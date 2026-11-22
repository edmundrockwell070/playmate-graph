#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
load_hbase.py —— 把 MapReduce 产出批量导入 HBase

设计要点（为什么用批量而不是逐条 Put）：
  HBase 单条 Put 是一次 RPC + 一次 WAL 写盘，3,700 款游戏约 10 万条边
  会产生 10 万次 RPC，非常慢。
  正确做法用 Table.put(List<Put>) 批量提交，配合关闭 autoFlush
  和调大 writeBuffer，吞吐能提升一个数量级。

RowKey 设计与 01_create_tables.hbase 保持一致：
  kg_node : <type>#<id>
  kg_edge : <src>#<predicate>#<dst>

用法（在装有 happybase 的 Ubuntu 上）：
    pip install happybase
    python load_hbase.py --mode all
    python load_hbase.py --mode nodes
    python load_hbase.py --mode edges --limit 1000
"""
import argparse
import csv
import json
import os
import sys
from collections import defaultdict

try:
    import happybase
except ImportError:
    happybase = None


BATCH = 1000
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def hbase_conn(host="localhost", port=9090):
    if happybase is None:
        raise RuntimeError("未安装 happybase，请先 pip install happybase")
    return happybase.Connection(host=host, port=port, timeout=30000)


def ensure_tables(conn):
    """幂等建表：已存在则跳过"""
    cf_node = {"info": {}, "attr": {}, "stat": {}}
    cf_edge = {"rel": {}, "meta": {}}

    existing = set(t.decode() if isinstance(t, bytes) else t for t in conn.tables())
    if "kg_node" not in existing:
        conn.create_table("kg_node", cf_node)
        print("[hbase] created kg_node")
    if "kg_edge" not in existing:
        conn.create_table("kg_edge", cf_edge)
        print("[hbase] created kg_edge")


def load_nodes(conn, games_csv, edges_csv):
    """游戏/标签/厂商 -> kg_node"""
    batch = conn.table("kg_node").batch(batch_size=BATCH)
    tag_cnt = defaultdict(int)
    dev_cnt = defaultdict(int)
    n_game = 0

    # 先扫一遍边表，统计标签和厂商的度数
    with open(edges_csv, encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        for row in r:
            t = row.get("target_type") or row.get("dst_type") or ""
            raw = row.get("target") or ""
            if not raw:
                continue
            local = raw.split(":", 1)[1] if ":" in raw else raw
            if t.lower() in ("tag", "标签"):
                tag_cnt[local] += 1
            elif t.lower() in ("developer", "publisher", "厂商"):
                dev_cnt[local] += 1

    # 游戏节点
    with open(games_csv, encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        for row in r:
            appid = row.get("appid") or row.get("id") or ""
            if not appid:
                continue
            rk = f"game#{appid}"
            data = {
                b"info:name": (row.get("name") or "").encode("utf-8"),
                b"info:type": b"game",
                b"attr:release_year": (row.get("release") or "")
                    .encode("utf-8"),
                b"attr:price": (row.get("price") or "").encode("utf-8"),
                b"attr:positive": (row.get("positive") or "").encode(),
                b"attr:negative": (row.get("negative") or "").encode(),
                b"attr:tags": (row.get("tags") or "").encode("utf-8"),
                b"attr:genres": (row.get("genres") or "").encode("utf-8"),
                b"attr:categories": (row.get("categories") or "").encode("utf-8"),
                b"attr:owners": (row.get("owners") or "").encode("utf-8"),
                b"stat:degree": str(tag_cnt.get(appid, 0)).encode(),
            }
            batch.put(rk, data)
            n_game += 1
            if n_game % 500 == 0:
                print(f"  nodes: {n_game} games ...", flush=True)

    # 标签节点
    for tag, deg in tag_cnt.items():
        if not tag:
            continue
        batch.put(f"tag#{tag}", {
            b"info:name": tag.encode("utf-8"),
            b"info:type": b"tag",
            b"stat:degree": str(deg).encode(),
        })

    # 厂商节点
    for dev, deg in dev_cnt.items():
        if not dev:
            continue
        batch.put(f"dev#{dev}", {
            b"info:name": dev.encode("utf-8"),
            b"info:type": b"developer",
            b"stat:degree": str(deg).encode(),
        })

    batch.send()
    print(f"[hbase] kg_node: {n_game} games, {len(tag_cnt)} tags, {len(dev_cnt)} devs")


def load_edges(conn, topk_tsv, edges_csv, limit=None):
    """
    1) has_tag 边：从 kg_edges.csv
    2) similar_to 边：从 MR4 Top-K 产出
    """
    batch = conn.table("kg_edge").batch(batch_size=BATCH)
    n = 0

    if os.path.exists(edges_csv):
        with open(edges_csv, encoding="utf-8-sig") as f:
            r = csv.DictReader(f)
            for row in r:
                # kg_edges.csv 实际表头: source,relation,target,source_type,target_type,weight,evidence
                # 其中 source/target 已带类型前缀，如 game:4435490 / dev:Infinity Ward
                src_raw = row.get("source") or ""
                dst_raw = row.get("target") or ""
                pred = row.get("relation") or "related_to"
                if not src_raw or not dst_raw:
                    continue

                # 统一成 <type>#<localId> 形式，与 kg_node 的 rowkey 对齐
                src = src_raw.replace(":", "#", 1)
                dst = dst_raw.replace(":", "#", 1)
                w = row.get("weight") or "1"

                # 正向 + 反向（图数据库常见做法，保证入边可查）
                batch.put(f"{src}#{pred}#{dst}", {
                    b"rel:weight": str(w).encode(),
                    b"rel:predicate": pred.encode("utf-8"),
                    b"meta:source": b"kg_edges.csv",
                })
                batch.put(f"{dst}#{pred}#{src}", {
                    b"rel:weight": str(w).encode(),
                    b"rel:predicate": pred.encode("utf-8"),
                    b"meta:source": b"kg_edges.csv",
                })
                n += 1
                if limit and n >= limit:
                    break
                if n % 2000 == 0:
                    print(f"  edges: {n} ...", flush=True)

    # similar_to 边（MR4 产出，带 Jaccard）
    if os.path.exists(topk_tsv):
        with open(topk_tsv, encoding="utf-8") as f:
            for line in f:
                p = line.rstrip("\r\n").split("\t")
                if len(p) != 4:
                    continue
                a, b, common, jac = p
                rk = f"game#{a}#similar_to#game#{b}"
                batch.put(rk, {
                    b"rel:weight": jac.encode(),
                    b"rel:jaccard": jac.encode(),
                    b"rel:common_tags": common.encode(),
                    b"rel:predicate": b"similar_to",
                    b"meta:source": b"mr4_topk",
                })
                n += 1

    batch.send()
    print(f"[hbase] kg_edge: {n} directed edges written")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="all", choices=["all", "nodes", "edges"])
    ap.add_argument("--games", default=os.path.join(PROJECT_ROOT, "data", "raw", "kg_games.csv"))
    ap.add_argument("--edges", default=os.path.join(PROJECT_ROOT, "data", "raw", "kg_edges.csv"))
    ap.add_argument("--topk", default=os.path.join(PROJECT_ROOT, "data", "out", "mr4c_topk.tsv"))
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=9090)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    conn = hbase_conn(args.host, args.port)
    try:
        ensure_tables(conn)
        if args.mode in ("all", "nodes"):
            load_nodes(conn, args.games, args.edges)
        if args.mode in ("all", "edges"):
            load_edges(conn, args.topk, args.edges, args.limit or None)
        print("[hbase] done")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
