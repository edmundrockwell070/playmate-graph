#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MR3 Mapper (阶段二) —— 关联规则挖掘（支持度 / 置信度 / 提升度）

输入：MR2 输出 tagA\ttagB\tcooc\tsupport
      tag_counts.tsv 通过 -file 分发到每个容器（Hadoop 分布式缓存）
输出：tagA\ttagB\tcooc\tsupport\tconf_A2B\tconf_B2A\tlift

三个标准度量的含义（可直接写进报告）：
  support(A,B)    = 共现游戏数 / 总游戏数
                     "全部游戏中有多大比例同时带这两个标签"
  confidence(A→B) = support(A,B) / support(A)
                     "带 A 标签的游戏里，有多少也带 B"
  lift(A,B)       = support(A,B) / (support(A) × support(B))
                     lift > 1 表示正相关；= 1 表示独立；< 1 表示互斥
"""
import os
import sys

try:
    sys.stdout.reconfigure(newline="\n", encoding="utf-8")
except Exception:
    pass

TOTAL_GAMES = int(os.environ.get("TOTAL_GAMES", "3758"))
MIN_CONF = 0.10      # 置信度阈值，过滤弱规则
MIN_LIFT = 1.00      # 只保留正相关规则


def load_tag_counts():
    for name in ("tag_counts.tsv", "tag_counts"):
        if os.path.exists(name):
            counts = {}
            with open(name, "r", encoding="utf-8") as f:
                for line in f:
                    p = line.rstrip("\r\n").split("\t")
                    if len(p) == 2:
                        try:
                            counts[p[0]] = int(p[1])
                        except ValueError:
                            pass
            return counts
    return {}


def main():
    counts = load_tag_counts()
    if not counts:
        sys.stderr.write("WARN: tag_counts.tsv 未找到，跳过置信度计算\n")

    for line in sys.stdin:
        line = line.rstrip("\r\n")
        if not line:
            continue
        p = line.split("\t")
        if len(p) < 4:
            continue

        a, b = p[0], p[1]
        try:
            cooc = int(p[2])
            support = float(p[3])
        except ValueError:
            continue

        ca = counts.get(a, 0)
        cb = counts.get(b, 0)
        if not ca or not cb:
            continue

        sa = ca / TOTAL_GAMES
        sb = cb / TOTAL_GAMES
        conf_ab = cooc / ca
        conf_ba = cooc / cb
        lift = support / (sa * sb) if (sa * sb) else 0.0

        if conf_ab < MIN_CONF and conf_ba < MIN_CONF:
            continue
        if lift < MIN_LIFT:
            continue

        sys.stdout.write("%s\t%s\t%d\t%.4f\t%.4f\t%.4f\t%.3f\n"
                         % (a, b, cooc, support, conf_ab, conf_ba, lift))


if __name__ == "__main__":
    main()
