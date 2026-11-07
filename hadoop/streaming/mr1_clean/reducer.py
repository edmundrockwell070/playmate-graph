#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MR1 Reducer —— 按 appid 聚合去重

输入：<appid>\t<23 列 TSV>（同一游戏可能被多个标签枚举反复采集）
输出：<appid>\t<23 列 TSV>，每个 appid 只保留"信息最全"的一条

去重策略：
  取 tags 数量最多的那条（标签越多信息越全）；
  若相同，取 positive 更大的（销量数据更可信）。
"""
import sys

try:
    sys.stdout.reconfigure(newline="\n", encoding="utf-8")
except Exception:
    pass


def score(fields):
    tags = fields[5].split("|") if len(fields) > 5 else []
    try:
        pos = int(fields[13])
    except Exception:
        pos = 0
    return (len([t for t in tags if t]), pos)


def main():
    cur_key = None
    best = None
    best_score = None

    for line in sys.stdin:
        line = line.rstrip("\r\n")
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) < 24:
            continue

        key, fields = parts[0], parts[1:]
        s = score(fields)

        if key != cur_key:
            if cur_key is not None and best is not None:
                sys.stdout.write(cur_key + "\t" + "\t".join(best) + "\n")
            cur_key, best, best_score = key, fields, s
        elif s > best_score:
            best, best_score = fields, s

    if cur_key is not None and best is not None:
        sys.stdout.write(cur_key + "\t" + "\t".join(best) + "\n")


if __name__ == "__main__":
    main()
