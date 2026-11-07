#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MR2 Mapper —— 标签共现统计（"购物篮"分析）

输入：MR1 清洗结果（第 7 列 = | 分隔的标签列表）
输出：<tagA \x01 tagB>\t1        tagA < tagB，保证同一对只计一次

关键点：复合 key
  Hadoop Streaming 只把"第一个 \t 之前的整段"当 key，
  所以标签对必须拼成单列复合 key，用 \x01（Hadoop 惯用二级分隔符）连接。
  这样 (Action, Indie) 与 (Action, RPG) 才是两个不同 key，
  reduce 端才能正确分组累加。

业务含义：
  把"一个游戏"看作一次交易、"标签"看作商品，
  统计标签对在同一游戏共同出现的次数 —— 这就是图谱中
  tag --co_occurs_with--> tag 边的直接来源。
"""
import sys

try:
    sys.stdout.reconfigure(newline="\n", encoding="utf-8")
except Exception:
    pass

SEP = "\x01"
MAX_TAGS = 20          # 单款游戏最多 20 个标签，C(20,2)=190 对，防组合爆炸


def main():
    for line in sys.stdin:
        line = line.rstrip("\r\n")
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue

        tags = sorted(set(t for t in parts[6].split("|") if t))[:MAX_TAGS]
        n = len(tags)
        if n < 2:
            continue

        for i in range(n):
            ti = tags[i]
            for j in range(i + 1, n):
                sys.stdout.write(ti + SEP + tags[j] + "\t1\n")


if __name__ == "__main__":
    main()
