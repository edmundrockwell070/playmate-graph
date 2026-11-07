#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MR4-C Reducer —— 每款游戏保留 Top-K 最相似邻居

输入：<appid>\t<neighbor>:<common>:<jaccard>   （一款游戏可能有上千条）
输出：appid\tneighbor\tcommon\tjaccard         （每款最多 K 行）

实现要点：
  用大小为 K 的小顶堆维护 Top-K，
  内存 O(K) 而非 O(degree)。
  巨型节点（共享 Action 标签的上千款游戏）也不会把 reducer 撑爆 ——
  这是相对"全量排序"的关键改进。
"""
import heapq
import os
import sys

try:
    sys.stdout.reconfigure(newline="\n", encoding="utf-8")
except Exception:
    pass

# 从环境变量读，便于集群上不改代码调参（run_cluster.sh 用 -cmdenv 传递）
TOPK = int(os.environ.get("TOPK", "15"))


def main():
    cur = None
    heap = []

    def flush(game, h):
        for sim, common, nb in heapq.nlargest(TOPK, h):
            sys.stdout.write("%s\t%s\t%d\t%.4f\n" % (game, nb, common, sim))

    for line in sys.stdin:
        line = line.rstrip("\r\n")
        if not line:
            continue
        p = line.split("\t")
        if len(p) != 2:
            continue
        game, val = p
        try:
            nb, common, sim = val.split(":")
            item = (float(sim), int(common), nb)
        except ValueError:
            continue

        if game == cur:
            heapq.heappush(heap, item)
            if len(heap) > TOPK * 4:        # 控制堆规模
                heap = heapq.nlargest(TOPK, heap)
        else:
            if cur is not None:
                flush(cur, heap)
            cur, heap = game, [item]

    if cur is not None:
        flush(cur, heap)


if __name__ == "__main__":
    main()
