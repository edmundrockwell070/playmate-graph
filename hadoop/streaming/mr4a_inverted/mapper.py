#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MR4-A Mapper —— 构建 "标签 -> 游戏" 倒排索引（含 IDF 高频标签过滤）

为什么需要倒排索引（分布式扩展的核心）：
  朴素做法：N 款游戏两两比较 = N(N-1)/2 次集合交集。
            N=3758 → 706 万次，单机 Python 尚可；
            N=5 万 → 12.5 亿次，单机直接崩。
  倒排索引：以标签为 key 把同标签游戏聚在一起，
            只有"共享至少一个标签"的游戏对才进入下一阶段。
            复杂度从 O(N²) 降到 Σ C(|posting_t|, 2)。

为什么还要过滤高频标签（IDF 思想）：
  "Singleplayer"(2852 款)、"Action"(1835 款) 这类标签几乎人人都有，
  区分度极低。若把它们算进 Jaccard，任意两款游戏都有 0.3+ 的相似度，
  推荐结果会退化成"什么都像"。
  更严重的是，巨型标签的倒排列表必须截断（否则 C(2852,2)=406 万对），
  截断会导致**投票丢失**、共同标签数被少算。

  因此本实现采用标准的 IDF 停用词策略：
    过滤掉 df > MAX_DF 的标签（df 来自 MR3 的 tag_counts.tsv），
    在**过滤后的标签空间**里统一计算 |A|、|B| 和 |A∩B|。
  这样既避免了蓄意截断导致的精度损失，也让相似度真正反映"口味接近"。

输入：MR1 清洗结果（第 7 列 = 标签列表）
      tag_df.tsv 通过 -file 分发（tag -> 文档频次），ML 里就是 df
输出：<tag>\t<appid>:<过滤后标签数>
"""
import os
import sys

try:
    sys.stdout.reconfigure(newline="\n", encoding="utf-8")
except Exception:
    pass

MAX_DF = int(os.environ.get("MAX_DF", "800"))   # 标签出现在超过此数目的游戏里就视为"通用标签"，过滤掉
MIN_TAGS = 5        # 过滤后标签数少于 5 的游戏不参与相似度计算


def load_df():
    for name in ("tag_counts.tsv", "tag_df.tsv", "tag_counts"):
        if os.path.exists(name):
            df = {}
            with open(name, "r", encoding="utf-8") as f:
                for line in f:
                    p = line.rstrip("\r\n").split("\t")
                    if len(p) == 2:
                        try:
                            df[p[0]] = int(p[1])
                        except ValueError:
                            pass
            return df
    return {}


def main():
    df = load_df()
    if not df:
        sys.stderr.write("WARN: tag_counts.tsv 未找到，将不过滤高频标签\n")

    for line in sys.stdin:
        line = line.rstrip("\r\n")
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue

        appid = parts[0]
        tags = set(t for t in parts[6].split("|") if t)

        # IDF 过滤：丢掉过于通用的标签
        if df:
            tags = set(t for t in tags if df.get(t, 0) <= MAX_DF)

        n = len(tags)
        if n < MIN_TAGS:
            continue

        for t in tags:
            sys.stdout.write("%s\t%s:%d\n" % (t, appid, n))


if __name__ == "__main__":
    main()
