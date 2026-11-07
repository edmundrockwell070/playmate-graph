#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MR3 Reducer (阶段一) —— 单标签频次汇总

输入：<tag>\t1
输出：<tag>\t<count>   -> tag_counts.tsv，供阶段二作为分布式缓存读入
"""
import sys

try:
    sys.stdout.reconfigure(newline="\n", encoding="utf-8")
except Exception:
    pass


def main():
    cur, cnt = None, 0
    for line in sys.stdin:
        line = line.rstrip("\r\n")
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        tag = parts[0]
        try:
            v = int(parts[1])
        except ValueError:
            continue

        if tag == cur:
            cnt += v
        else:
            if cur is not None:
                sys.stdout.write("%s\t%d\n" % (cur, cnt))
            cur, cnt = tag, v

    if cur is not None:
        sys.stdout.write("%s\t%d\n" % (cur, cnt))


if __name__ == "__main__":
    main()
