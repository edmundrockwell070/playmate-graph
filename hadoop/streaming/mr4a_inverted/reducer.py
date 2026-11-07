#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MR4-A Reducer —— 输出倒排列表

输入：<tag>\t<appid>:<tagsize>
输出：<tag>\t<appid>:<tagsize>,<appid>:<tagsize>,...

说明：
  由于 mapper 已经按 IDF 过滤掉高频标签，
  这里每个标签的倒排长度都 <= MAX_DF (800)，
  不再需要截断 —— 也就不会出现"投票丢失"导致的共同标签数偏少。
  C(800,2) = 319,600 对是单标签的上界，可接受。
"""
import sys

try:
    sys.stdout.reconfigure(newline="\n", encoding="utf-8")
except Exception:
    pass

MAX_POSTING = 900      # 安全阀（略高于 MAX_DF，正常不会触发）


def main():
    cur_tag = None
    items = []

    def emit(tag, lst):
        lst.sort(key=lambda x: -x[1])
        if len(lst) > MAX_POSTING:
            sys.stderr.write("reporter:counter:MR4A,posting_truncated,1\n")
            lst = lst[:MAX_POSTING]
        body = ",".join("%s:%d" % (a, n) for a, n in lst)
        sys.stdout.write(tag + "\t" + body + "\n")

    for line in sys.stdin:
        line = line.rstrip("\r\n")
        if not line:
            continue
        p = line.split("\t")
        if len(p) != 2:
            continue
        tag, val = p
        try:
            appid, n = val.split(":")
            n = int(n)
        except ValueError:
            continue

        if tag == cur_tag:
            items.append((appid, n))
        else:
            if cur_tag is not None:
                emit(cur_tag, items)
            cur_tag, items = tag, [(appid, n)]

    if cur_tag is not None:
        emit(cur_tag, items)


if __name__ == "__main__":
    main()
