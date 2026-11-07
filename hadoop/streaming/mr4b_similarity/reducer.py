#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MR4-B Reducer —— 计算 Jaccard 相似度（流式输出，不做全局排序）

输入：<appidA \x01 appidB>\t1     （每共享一个标签就有一个 1）
输出：appidA\tappidB\tcommon\tjaccard

Jaccard(A,B) = |A∩B| / |A∪B| = common / (na + nb - common)

|A|、|B| 来自 side file game_tagsize.tsv（约 40 KB，用 -file 分发）。

工程要点：
  本阶段刻意只算相似度、不做 Top-K。
  因为全局 Top-K 需要把所有候选对读进内存排序，数据一大就 OOM。
  Top-K 交给 MR4-C 按游戏分组用堆来做 —— 内存只有 O(K)。
  这是"流式 reduce"的正确写法，可作为报告里的工程细节。
"""
import os
import sys

try:
    sys.stdout.reconfigure(newline="\n", encoding="utf-8")
except Exception:
    pass

MIN_COMMON = 8          # 至少共享 8 个标签才算相似（降噪）


def load_sizes():
    for name in ("game_tagsize.tsv", "game_tagsize"):
        if os.path.exists(name):
            sizes = {}
            with open(name, "r", encoding="utf-8") as f:
                for line in f:
                    p = line.rstrip("\r\n").split("\t")
                    if len(p) == 2:
                        try:
                            sizes[p[0]] = int(p[1])
                        except ValueError:
                            pass
            return sizes
    return {}


def main():
    sizes = load_sizes()
    if not sizes:
        sys.stderr.write("WARN: game_tagsize.tsv 未找到，相似度无法计算\n")

    SEP = "\x01"
    cur = None
    common = 0

    def emit(pair, c):
        if c < MIN_COMMON or SEP not in pair:
            return
        a, b = pair.split(SEP, 1)
        na, nb = sizes.get(a, 0), sizes.get(b, 0)
        if not na or not nb:
            return
        union = na + nb - c
        if union <= 0:
            return
        sys.stdout.write("%s\t%s\t%d\t%.4f\n" % (a, b, c, c / union))

    for line in sys.stdin:
        line = line.rstrip("\r\n")
        if not line:
            continue
        p = line.split("\t")
        if len(p) < 2:
            continue
        pair = p[0]
        try:
            v = int(p[1])
        except ValueError:
            continue

        if pair == cur:
            common += v
        else:
            if cur is not None:
                emit(cur, common)
            cur, common = pair, v

    if cur is not None:
        emit(cur, common)


if __name__ == "__main__":
    main()
