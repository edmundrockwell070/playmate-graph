#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MR3 Mapper (阶段一) —— 单标签频次

为了算置信度 confidence(A→B) = support(A,B) / support(A)，
需要每个标签单独出现的次数。

输入：MR1 清洗结果（第 7 列 = 标签列表）
输出：<tag>\t1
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
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        for t in set(t for t in parts[6].split("|") if t):
            sys.stdout.write(t + "\t1\n")


if __name__ == "__main__":
    main()
