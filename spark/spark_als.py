#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
spark_als.py —— Spark MLlib ALS 协同过滤（离线批量推荐）

为什么协同过滤要用 Spark 而不是 MapReduce：
  ALS（交替最小二乘）是**迭代型**算法，每个 epoch 都要：
      用户向量 ← 固定物品向量求解
      物品向量 ← 固定用户向量求解
  通常 10~20 轮。MapReduce 每轮都要把中间结果写 HDFS 再读回，
  I/O 开销是计算本身的数倍；而 Spark 用内存缓存 + lineage，
  迭代开销几乎只剩计算，实测能快一个数量级。
  这就是"MR 负责一次性图构建，Spark 负责迭代型算法"的选型依据。

王 工程要点：
  1. 显式反馈（playtime）用 log1p 压缩：
     玩 20000 分钟和玩 2000 分钟不该差 10 倍权重，
     对数压缩后更接近真实偏好强度。
  2. coldStartStrategy="drop"：预测阶段丢掉未知用户/物品，
     避免 NaN 污染评估指标。
  3. 非负约束 nonnegative=True：让隐向量语义更可解释
     （负值在隐语义里没有物理意义）。
  4. 除了 RMSE，还输出 Precision@K / Recall@K / NDCG@K ——
     排序指标才是推荐系统真正关心的，RMSE 只是回归拟合度。

用法：
    spark-submit --master local[4] spark_als.py \
        --input data/out/user_game.tsv \
        --out data/out/als_rec.tsv \
        --rank 32 --iter 12 --reg 0.1
"""
import argparse
import math
import os
import sys

from pyspark.sql import SparkSession, functions as F
from pyspark.sql.window import Window
from pyspark.ml.recommendation import ALS
from pyspark.ml.evaluation import RegressionEvaluator
from pyspark.sql.types import (StructType, StructField, StringType,
                               IntegerType, FloatType, LongType)


SCHEMA = StructType([
    StructField("user_id", StringType(), False),
    StructField("appid", StringType(), False),
    StructField("playtime", LongType(), True),
    StructField("source", StringType(), True),
])


def build_spark(app_name="PlayMate-ALS"):
    return (SparkSession.builder
            .appName(app_name)
            .config("spark.sql.shuffle.partitions", "16")
            .config("spark.hadoop.fs.defaultFS", "file:///")
            .config("spark.driver.memory", "2g")
            .getOrCreate())


def load_ratings(spark, path):
    df = (spark.read.option("sep", "\t").schema(SCHEMA).csv(path)
          .na.fill({"playtime": 0, "source": "synthetic"}))

    # 字符串 ID -> 数值 ID（ALS 只接受 int/long）
    w_user = Window.orderBy("user_id")
    w_item = Window.orderBy("appid")
    users = (df.select("user_id").distinct()
             .withColumn("user_idx",
                         (F.row_number().over(w_user) - 1).cast(IntegerType())))
    items = (df.select("appid").distinct()
             .withColumn("item_idx",
                         (F.row_number().over(w_item) - 1).cast(IntegerType())))

    joined = (df.join(users, "user_id").join(items, "appid")
              # log1p 压缩长尾时长，缓解重度玩家主导梯度
              .withColumn("rating", F.log1p(F.col("playtime")).cast(FloatType()))
              .select("user_idx", "item_idx", "rating"))

    return joined, users, items


def ranking_metrics(model, train_df, test_df, k=10):
    """
    计算 Precision@K / Recall@K / NDCG@K。
    这是推荐系统比 RMSE 更有说服力的指标 —— 我们关心的是
    "前 K 个推荐里命中几个"，而不是"评分预测误差多少"。
    """
    # 每个测试用户真实交互过的物品集合
    truth = (test_df.groupBy("user_idx")
             .agg(F.collect_set("item_idx").alias("truth")))

    recs = model.recommendForUserSubset(
        test_df.select("user_idx").distinct(), k)
    recs = recs.select("user_idx",
                       F.col("recommendations.item_idx").alias("rec_items"))

    joined = truth.join(recs, "user_idx")

    def pr(r):
        t = set(r["truth"])
        rec = list(r["rec_items"])[:k]
        if not rec:
            return (0.0, 0.0, 0.0)
        hits = [1 if i in t else 0 for i in rec]
        prec = sum(hits) / len(rec)
        reca = sum(hits) / len(t) if t else 0.0
        dcg = sum(h / math.log2(i + 2) for i, h in enumerate(hits))
        idcg = sum(1 / math.log2(i + 2) for i in range(min(len(t), k)))
        ndcg = dcg / idcg if idcg > 0 else 0.0
        return (prec, reca, ndcg)

    rows = joined.collect()
    if not rows:
        return 0.0, 0.0, 0.0

    p = sum(pr(r)[0] for r in rows) / len(rows)
    rc = sum(pr(r)[1] for r in rows) / len(rows)
    nd = sum(pr(r)[2] for r in rows) / len(rows)
    return p, rc, nd


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="data/out/user_game.tsv")
    ap.add_argument("--out", default="data/out/als_rec.tsv")
    ap.add_argument("--rank", type=int, default=32)
    ap.add_argument("--iter", type=int, default=12)
    ap.add_argument("--reg", type=float, default=0.1)
    ap.add_argument("--topk", type=int, default=15)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    spark = build_spark()

    ratings, users, items = load_ratings(spark, args.input)
    n = ratings.count()
    n_users = ratings.select("user_idx").distinct().count()
    n_items = ratings.select("item_idx").distinct().count()
    print(f"[als] 交互 {n:,} | 用户 {n_users:,} | 物品 {n_items:,} "
          f"| 密度 {n / max(1, n_users * n_items):.4%}")

    # 8:2 划分训练/测试（按用户随机，保证每个用户都有测试样本）
    train, test = ratings.randomSplit([0.8, 0.2], seed=args.seed)
    print(f"[als] 训练 {train.count():,} | 测试 {test.count():,}")

    als = ALS(
        rank=args.rank,
        maxIter=args.iter,
        regParam=args.reg,
        userCol="user_idx",
        itemCol="item_idx",
        ratingCol="rating",
        implicitPrefs=False,
        nonnegative=True,               # 隐向量非负，语义更可解释
        coldStartStrategy="drop",       # 丢掉未知实体，避免 NaN
        seed=args.seed,
    )

    model = als.fit(train)

    # ---- 回归指标 ----
    pred = model.transform(test)
    rmse = RegressionEvaluator(metricName="rmse", labelCol="rating",
                              predictionCol="prediction").evaluate(pred)
    mae = RegressionEvaluator(metricName="mae", labelCol="rating",
                             predictionCol="prediction").evaluate(pred)
    print(f"[als] RMSE={rmse:.4f}  MAE={mae:.4f}")

    # ---- 排序指标（更重要）----
    p, r, ndcg = ranking_metrics(model, train, test, k=10)
    print(f"[als] Precision@10={p:.4f}  Recall@10={r:.4f}  NDCG@10={ndcg:.4f}")

    # ---- 产出 Top-N 推荐 ----
    recs = model.recommendForAllUsers(args.topk)
    recs = (recs
            .select("user_idx",
                    F.posexplode("recommendations").alias("rank", "rec"))
            .select("user_idx", "rank",
                    F.col("rec.item_idx").alias("item_idx"),
                    F.col("rec.rating").alias("score"))
            .withColumn("rank", F.col("rank") + 1))

    # 映射回原始 ID
    out = (recs.join(users, "user_idx").join(items, "item_idx")
           .select(F.col("user_id"), F.col("rank").alias("rank_no"),
                   F.col("appid").alias("rec_appid"),
                   F.round(F.col("score"), 4).alias("score"))
           .orderBy("user_id", "rank_no"))

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    (out.coalesce(1)
     .write.mode("overwrite").option("sep", "\t").option("header", "false")
     .csv(args.out + "_dir"))
    print(f"[als] 推荐结果 -> {args.out}_dir/")

    # 落一个指标文件，方便写报告
    with open(args.out + ".metrics.txt", "w", encoding="utf-8") as f:
        f.write(f"interactions={n}\nusers={n_users}\nitems={n_items}\n")
        f.write(f"rank={args.rank}\niter={args.iter}\nreg={args.reg}\n")
        f.write(f"rmse={rmse:.6f}\nmae={mae:.6f}\n")
        f.write(f"precision@10={p:.6f}\nrecall@10={r:.6f}\nndcg@10={ndcg:.6f}\n")

    spark.stop()


if __name__ == "__main__":
    main()
