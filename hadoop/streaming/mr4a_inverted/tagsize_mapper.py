#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MR4-A2 Mapper (map-only 作业) —— 从倒排表重建"过滤后标签数"

为什么需要：
  MR4-B 计算 Jaccard 需要 |A|、|B|（每款游戏的有效标签数）。
  但经过 IDF 过滤后，原始 tagsize 已经不准了。
  而一款游戏在倒排表里出现几次，就说明它有几个有效标签 ——
  因此直接统计倒排表中的出现次数，就能精确还原过滤后的标签数。

这个做法在分布式下同样成立（不需要广播全局状态），
是比"再跑一遍清洗"更省的写法。

输入：<tag>\t<appid>:<n>,<appid>:<n>,...
输出：<appid>\t<count>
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
        if len(p) != 2:
            continue
        for item in p[1].split(","):
            appid = item.split(":", 1)[0]
            if appid:
                sys.stdout.write(appid + "\t1\n")


if __name__ == "__main__":
    main()
