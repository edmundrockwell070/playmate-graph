#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MR4-C Mapper —— 无向相似对拆成双向

输入：appidA\tappidB\tcommon\tjaccard
输出：appidA\t<appidB>:<common>:<jaccard>
      appidB\t<appidA>:<common>:<jaccard>

为什么拆：
  Top-K 是"每款游戏保留最相似的 K 个邻居"，属于按游戏分组的问题。
  无向边拆成双向后，以游戏为 key 做一次 shuffle，
  每款游戏的 Top-K 就能在各自 reducer 里独立完成。
"""
import sys

try:
    sys.stdout.reconfigure(newline="\n", encoding="utf-8")
except Exception:
    pass


def main():
    for line in sys.stdin:
        line = line.rstrip("\r\n")
        if not line:
            continue
        p = line.split("\t")
        if len(p) != 4:
            continue
        a, b, common, sim = p
        sys.stdout.write("%s\t%s:%s:%s\n" % (a, b, common, sim))
        sys.stdout.write("%s\t%s:%s:%s\n" % (b, a, common, sim))


if __name__ == "__main__":
    main()
