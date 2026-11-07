#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MR4-B Mapper —— 倒排列表 -> 候选游戏对（候选剪枝）

输入：<tag>\t<appid:tagsize,...>
输出：<appidA \x01 appidB>\t1

思路：
  同一标签下任意两款游戏构成候选对；
  候选对被"共享的每个标签"各投票一次，
  累加结果就是共同标签数（common），reduce 端再算 Jaccard。

复杂度对比（写进报告的数字）：
  朴素两两比较 : N(N-1)/2，N=3758 → 7,059,403 对
  倒排候选剪枝 : Σ C(|posting_t|,2)，只生成真正共享标签的对
"""
import sys

try:
    sys.stdout.reconfigure(newline="\n", encoding="utf-8")
except Exception:
    pass

SEP = "\x01"
MAX_POSTING = 800


def main():
    for line in sys.stdin:
        line = line.rstrip("\r\n")
        if not line:
            continue
        p = line.split("\t")
        if len(p) != 2:
            continue
        _tag, posting = p

        games = []
        for item in posting.split(","):
            try:
                appid, n = item.split(":")
                games.append((appid, int(n)))
            except ValueError:
                continue

        if len(games) < 2:
            continue
        if len(games) > MAX_POSTING:
            games = games[:MAX_POSTING]

        m = len(games)
        for i in range(m):
            ai = games[i][0]
            for j in range(i + 1, m):
                aj = games[j][0]
                # 保证 (A,B) 与 (B,A) 落到同一 key
                if ai <= aj:
                    sys.stdout.write(ai + SEP + aj + "\t1\n")
                else:
                    sys.stdout.write(aj + SEP + ai + "\t1\n")


if __name__ == "__main__":
    main()
