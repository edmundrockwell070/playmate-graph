#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
spark_graph.py —— Spark GraphFrames 图分析（PageRank / 连通分量 / 社区 / 度数）

为什么图算法必须用 Spark：
  PageRank、社区发现这类算法本质上也是**迭代**的（PageRank 默认 10~20 轮，
  每轮把节点权重沿边传播一次）。MapReduce 每轮都要落 HDFS，
  而 Spark GraphX/GraphFrames 把图和消息都缓存在内存，
  Pregel 模型的 sendMsg/mergeMsg 在同一个 stage 内完成。

  GraphFrames 是 Spark 上更易用的图库（DataFrame API + Motif 查询），
  比 GraphX 的 RDD 风格更适合做"多跳路径查询"这类业务表达。

本作业输出：
  1. PageRank：找出图谱里的"核心游戏"（被大量相似边指向的枢纽）
  2. 连通分量：检验图谱是否连通，孤立子图有多少
  3. 度数分布：识别超级节点（长尾标签），为 HBase 分区设计提供依据
  4. Motif 查询：两跳相似游戏 —— 这正是在线"猜你喜欢"的召回逻辑
  5. 标签传播：把大连通分量拆成可浏览的相似游戏社区

用法：
    bash spark/run_graph.sh --edges data/out/mr4c_topk.tsv
"""
import argparse
import os
import sys

from pyspark.sql import SparkSession, functions as F


def build_spark(app_name="PlayMate-Graph"):
    jar_dir = "/home/lab/graphframes-jars"
    jars = ["graphframes-spark3_2.12-0.12.3.jar",
            "graphframes-graphx-spark3_2.12-0.12.3.jar",
            "datasketches-java-6.2.0.jar",
            "datasketches-memory-3.0.2.jar"]
    return (SparkSession.builder
            .appName(app_name)
            .config("spark.sql.shuffle.partitions", "16")
            .config("spark.hadoop.fs.defaultFS", "file:///")
            .config("spark.jars", ",".join(os.path.join(jar_dir, j) for j in jars))
            .getOrCreate())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--edges", default="data/out/mr4c_topk.tsv")
    ap.add_argument("--out", default="data/out/graph_analysis")
    ap.add_argument("--topk", type=int, default=10)
    ap.add_argument("--communities-only", action="store_true",
                    help="只重算标签传播社区，不重复 PageRank/Motif 等任务")
    args = ap.parse_args()

    spark = build_spark()
    sc = spark.sparkContext
    sc.setLogLevel("WARN")
    sc.setCheckpointDir("file:///home/lab/playmate/data/checkpoints")

    # 读相似度边：appid_a \t appid_b \t common \t jaccard
    edges = (spark.read.option("sep", "\t").csv(args.edges)
             .toDF("src", "dst", "common", "jaccard")
             .withColumn("common", F.col("common").cast("int"))
             .withColumn("jaccard", F.col("jaccard").cast("double"))
             .filter(F.col("src").isNotNull() & F.col("dst").isNotNull()))
    edges.cache()

    n_edges = edges.count()
    print(f"[graph] 相似度边 {n_edges:,}")

    # 顶点表：从边里取所有出现过的节点
    verts = (edges.select("src").union(edges.select("dst"))
             .distinct().withColumnRenamed("src", "id"))
    n_verts = verts.count()
    print(f"[graph] 顶点 {n_verts:,} | 平均度数 {2 * n_edges / max(1, n_verts):.2f}")

    from graphframes import GraphFrame
    g = GraphFrame(verts, edges.select("src", "dst", "jaccard"))

    # Top-K 相似边是有向的；社区发现按无向邻接关系传播标签。
    community_edges = (edges.select("src", "dst")
                       .union(edges.select(F.col("dst").alias("src"),
                                           F.col("src").alias("dst")))
                       .filter(F.col("src") != F.col("dst"))
                       .distinct())
    community_graph = GraphFrame(verts, community_edges)
    communities = community_graph.labelPropagation(maxIter=5)
    os.makedirs(args.out, exist_ok=True)
    (communities.select("id", "label").coalesce(1).write.mode("overwrite")
     .option("header", "true").csv(os.path.join(args.out, "communities")))
    n_communities = communities.select("label").distinct().count()
    biggest = (communities.groupBy("label").count()
               .orderBy(F.desc("count")).first()["count"])
    print(f"[graph] 标签传播社区 {n_communities} 个 | 最大社区 {biggest:,} 游戏")
    communities.unpersist()
    if args.communities_only:
        spark.stop()
        return

    # ---- 1. 度数分布（识别超级节点）----
    deg = (g.degrees
           .orderBy(F.desc("degree")))
    print("[graph] 度数 Top-5:")
    for r in deg.limit(5).collect():
        print(f"   {r['id']:>10s}  degree={r['degree']}")

    # ---- 2. 连通分量 ----
    cc = g.connectedComponents()
    n_comp = cc.select("component").distinct().count()
    largest = (cc.groupBy("component").count()
               .orderBy(F.desc("count")).limit(1).collect()[0]["count"])
    print(f"[graph] 连通分量 {n_comp} 个 | 最大分量 {largest:,} "
          f"({largest / max(1, n_verts):.2%})")
    if n_comp > 1 and largest / n_verts < 0.9:
        print("[graph] ⚠ 图谱碎片化，建议降低 MIN_COMMON 阈值或增加采集量")

    # ---- 3. PageRank（找核心游戏）----
    pr = g.pageRank(resetProbability=0.15, maxIter=10)
    top_pr = pr.vertices.orderBy(F.desc("pagerank")).limit(args.topk)
    print(f"[graph] PageRank Top-{args.topk}:")
    for r in top_pr.collect():
        print(f"   {r['id']:>10s}  pagerank={r['pagerank']:.6f}")

    # ---- 4. Motif 查询：两跳相似（在线召回逻辑的离线验证）----
    # a -> b -> c 且 a != c，即为"你可能也喜欢"的二跳候选
    motifs = (g.find("(a)-[]->(b); (b)-[]->(c)")
              .filter("a.id != c.id")
              .select(F.col("a.id").alias("user_game"),
                      F.col("b.id").alias("via"),
                      F.col("c.id").alias("candidate")))
    n_motifs = motifs.count()
    print(f"[graph] 二跳候选 {n_motifs:,} 条")

    # ---- 输出 ----
    os.makedirs(args.out, exist_ok=True)
    (deg.coalesce(1).write.mode("overwrite")
     .option("header", "true").csv(os.path.join(args.out, "degree")))
    (cc.coalesce(1).write.mode("overwrite")
     .option("header", "true").csv(os.path.join(args.out, "components")))
    (pr.vertices.select("id", "pagerank").coalesce(1).write.mode("overwrite")
     .option("header", "true").csv(os.path.join(args.out, "pagerank")))
    (motifs.limit(200000).coalesce(1).write.mode("overwrite")
     .option("header", "true").csv(os.path.join(args.out, "two_hop")))

    print(f"[graph] 结果 -> {args.out}/")
    spark.stop()


if __name__ == "__main__":
    main()
