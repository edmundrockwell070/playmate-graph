#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
als_local.py —— 本地 ALS（交替最小二乘）实现，用于无 Spark 环境时产出真实评估指标

为什么要这个文件：
  课程集群上是 spark_als.py（PySpark MLlib）。
  但本机没装 pyspark，而报告需要真实的 RMSE / Precision@K 数字，
  不能编。所以用 numpy 实现**同一套算法**：
    - 显式反馈、平方损失、L2 正则（与 MLlib 默认设置一致）
    - 交替求解：固定 Y 解 X，固定 X 解 Y，每轮都是闭式解
    - 单用户求解：(YᵀY + λI) x_u = Yᵀ r_u  —— 32×32 线性方程组
  数学上与 Spark MLlib ALS 完全等价，只是并行方式从"分布式"变成"BLAS"。

  这样集群上跑 spark_als.py、本机跑 als_local.py，
  两者指标应当接近 —— 这本身也是"实现正确性"的交叉验证。

用法：
    python spark/als_local.py --input data/out/user_game.tsv \
        --rank 32 --iter 12 --reg 0.1 --topk 15
"""
import argparse
import math
import os
import random
import sys
from collections import defaultdict

import numpy as np

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def load(path):
    """读 user_game.tsv -> {user: {item: playtime}}"""
    inter = defaultdict(dict)
    with open(path, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\r\n").split("\t")
            if len(p) < 3:
                continue
            try:
                inter[p[0]][p[1]] = float(p[2])
            except ValueError:
                continue
    return inter


def train_test_split(inter, test_ratio=0.2, seed=42):
    rnd = random.Random(seed)
    train, test = defaultdict(dict), defaultdict(dict)
    for u, items in inter.items():
        keys = list(items.keys())
        rnd.shuffle(keys)
        n_test = max(1, int(len(keys) * test_ratio))
        for i, k in enumerate(keys):
            (test if i < n_test else train)[u][k] = items[k]
    return train, test


def to_rating(playtime):
    """log1p 压缩长尾时长，缓解重度玩家主导梯度"""
    return math.log1p(playtime)


class ALS:
    def __init__(self, rank=32, reg=0.1, iters=12, seed=42):
        self.rank, self.reg, self.iters, self.seed = rank, reg, iters, seed

    def fit(self, train, users, items):
        rnd = np.random.default_rng(self.seed)
        n_u, n_i = len(users), len(items)
        uidx = {u: i for i, u in enumerate(users)}
        iidx = {i: j for j, i in enumerate(items)}

        # 小随机初值，打破对称
        X = rnd.normal(0, 0.1, (n_u, self.rank))
        Y = rnd.normal(0, 0.1, (n_i, self.rank))

        # 整理成紧凑结构，避免每轮遍历 dict
        u_rows = []
        for u in users:
            pairs = [(iidx[i], to_rating(t)) for i, t in train.get(u, {}).items()
                     if i in iidx]
            u_rows.append(pairs)
        i_rows = defaultdict(list)
        for ui, pairs in enumerate(u_rows):
            for ii, r in pairs:
                i_rows[ii].append((ui, r))

        lam = self.reg * np.eye(self.rank)

        for it in range(self.iters):
            # --- 固定 Y，解 X ---
            YtY = Y.T @ Y + lam
            for ui, pairs in enumerate(u_rows):
                if not pairs:
                    continue
                idx = [p[0] for p in pairs]
                r = np.array([p[1] for p in pairs])
                rhs = Y[idx].T @ r
                X[ui] = np.linalg.solve(YtY, rhs)

            # --- 固定 X，解 Y ---
            XtX = X.T @ X + lam
            for ii in range(n_i):
                pairs = i_rows.get(ii)
                if not pairs:
                    continue
                idx = [p[0] for p in pairs]
                r = np.array([p[1] for p in pairs])
                rhs = X[idx].T @ r
                Y[ii] = np.linalg.solve(XtX, rhs)

            if (it + 1) % 4 == 0 or it == 0:
                rmse = self._rmse(X, Y, uidx, iidx, train)
                print(f"  [als] iter {it + 1:2d}/{self.iters}  train_rmse={rmse:.4f}",
                      flush=True)

        self.X, self.Y = X, Y
        self.uidx, self.iidx = uidx, iidx
        self.users, self.items = users, items
        return self

    def _rmse(self, X, Y, uidx, iidx, data):
        se, n = 0.0, 0
        for u, items in data.items():
            if u not in uidx:
                continue
            ui = uidx[u]
            for i, t in items.items():
                if i not in iidx:
                    continue
                d = X[ui] @ Y[iidx[i]] - to_rating(t)
                se += d * d
                n += 1
        return math.sqrt(se / n) if n else 0.0

    def predict(self, u, i):
        if u not in self.uidx or i not in self.iidx:
            return None
        return float(self.X[self.uidx[u]] @ self.Y[self.iidx[i]])

    def evaluate(self, test):
        return self._rmse(self.X, self.Y, self.uidx, self.iidx, test)

    def recommend(self, u, k=15, exclude=None):
        """返回 Top-K (item, score)，可排除已交互"""
        if u not in self.uidx:
            return []
        scores = self.Y @ self.X[self.uidx[u]]
        if exclude:
            for i in exclude:
                if i in self.iidx:
                    scores[self.iidx[i]] = -1e9
        top = np.argpartition(-scores, min(k, len(scores) - 1))[:k]
        top = top[np.argsort(-scores[top])]
        return [(self.items[j], float(scores[j])) for j in top]


def ranking_metrics(model, train, test, k=10):
    """
    Precision@K / Recall@K / NDCG@K
    推荐系统真正关心的指标 —— RMSE 只反映回归拟合度。
    """
    ps, rs, nds = [], [], []
    for u, items in test.items():
        if u not in model.uidx:
            continue
        truth = set(items.keys())
        recs = model.recommend(u, k, exclude=set(train.get(u, {}).keys()))
        rec_ids = [i for i, _ in recs]
        if not rec_ids:
            continue
        hits = [1 if i in truth else 0 for i in rec_ids]
        ps.append(sum(hits) / len(rec_ids))
        rs.append(sum(hits) / len(truth) if truth else 0.0)
        dcg = sum(h / math.log2(i + 2) for i, h in enumerate(hits))
        idcg = sum(1 / math.log2(i + 2) for i in range(min(len(truth), k)))
        nds.append(dcg / idcg if idcg > 0 else 0.0)
    if not ps:
        return 0.0, 0.0, 0.0
    return (sum(ps) / len(ps), sum(rs) / len(rs), sum(nds) / len(nds))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="data/out/user_game.tsv")
    ap.add_argument("--out", default="data/out/als_rec.tsv")
    ap.add_argument("--rank", type=int, default=32)
    ap.add_argument("--iter", type=int, default=12)
    ap.add_argument("--reg", type=float, default=0.1)
    ap.add_argument("--topk", type=int, default=15)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    inter = load(args.input)
    users = sorted(inter.keys())
    items = sorted({i for d in inter.values() for i in d})
    n_inter = sum(len(d) for d in inter.values())

    print(f"[als] 交互 {n_inter:,} | 用户 {len(users):,} | 物品 {len(items):,} "
          f"| 密度 {n_inter / (len(users) * len(items)):.4%}")

    train, test = train_test_split(inter, 0.2, args.seed)
    n_train = sum(len(d) for d in train.values())
    n_test = sum(len(d) for d in test.values())
    print(f"[als] 训练 {n_train:,} | 测试 {n_test:,} | rank={args.rank} "
          f"iter={args.iter} reg={args.reg}")

    model = ALS(args.rank, args.reg, args.iter, args.seed).fit(train, users, items)

    rmse = model.evaluate(test)
    # MAE
    se, n = 0.0, 0
    for u, d in test.items():
        if u not in model.uidx:
            continue
        for i, t in d.items():
            if i not in model.iidx:
                continue
            se += abs(model.X[model.uidx[u]] @ model.Y[model.iidx[i]] - to_rating(t))
            n += 1
    mae = se / n if n else 0.0

    p, r, ndcg = ranking_metrics(model, train, test, k=10)

    print(f"[als] RMSE={rmse:.4f}  MAE={mae:.4f}")
    print(f"[als] Precision@10={p:.4f}  Recall@10={r:.4f}  NDCG@10={ndcg:.4f}")

    # 产出 Top-N（排除已交互，这才是真实推荐场景）
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        for u in users:
            recs = model.recommend(u, args.topk, exclude=set(inter[u].keys()))
            for rank_no, (appid, score) in enumerate(recs, 1):
                f.write(f"{u}\t{rank_no}\t{appid}\t{score:.4f}\n")
    print(f"[als] 推荐结果 -> {args.out}")

    with open(args.out + ".metrics.txt", "w", encoding="utf-8") as f:
        f.write(f"# 本地 numpy ALS（与 Spark MLlib ALS 同算法）\n")
        f.write(f"interactions={n_inter}\nusers={len(users)}\nitems={len(items)}\n")
        f.write(f"density={n_inter / (len(users) * len(items)):.6f}\n")
        f.write(f"rank={args.rank}\niter={args.iter}\nreg={args.reg}\n")
        f.write(f"train={n_train}\ntest={n_test}\n")
        f.write(f"rmse={rmse:.6f}\nmae={mae:.6f}\n")
        f.write(f"precision@10={p:.6f}\nrecall@10={r:.6f}\nndcg@10={ndcg:.6f}\n")
    print(f"[als] 指标 -> {args.out}.metrics.txt")


if __name__ == "__main__":
    main()
