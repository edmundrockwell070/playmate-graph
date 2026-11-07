#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MR2 Reducer —— 累加标签共现次数 + 计算支持度

输入：<tagA \x01 tagB>\t1
输出：tagA\ttagB\tcooc_count\tsupport

support = 共现游戏数 / 游戏总数
  游戏总数由环境变量 TOTAL_GAMES 传入（默认 3758）
  集群运行：-cmdenv TOTAL_GAMES=3758
"""
import os
import sys

try:
    sys.stdout.reconfigure(newline="\n", encoding="utf-8")
except Exception:
    pass

SEP = "\x01"
MIN_COOC = 3        # 共现 < 3 次视为噪声，不入图
TOTAL_GAMES = int(os.environ.get("TOTAL_GAMES", "3758"))


def main():
    cur = None
    cnt = 0

    def emit(pair, c):
        if c < MIN_COOC or SEP not in pair:
            return
        a, b = pair.split(SEP, 1)
        support = c / TOTAL_GAMES
        sys.stdout.write("%s\t%s\t%d\t%.4f\n" % (a, b, c, support))

    for line in sys.stdin:
        line = line.rstrip("\r\n")
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        pair = parts[0]
        try:
            v = int(parts[1])
        except ValueError:
            continue

        if pair == cur:
            cnt += v
        else:
            if cur is not None:
                emit(cur, cnt)
            cur, cnt = pair, v

    if cur is not None:
        emit(cur, cnt)


if __name__ == "__main__":
    main()
