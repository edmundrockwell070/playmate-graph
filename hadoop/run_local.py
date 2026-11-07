#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_local.py —— Hadoop Streaming 的本地模拟器（开发调试 / 结果验证）

严格复现 Hadoop Streaming 的执行语义：

    cat input | mapper | shuffle&sort | reducer > output

其中 shuffle_sort 相当于 Hadoop 的 shuffle & sort 阶段（按 key 排序分组）。
因此同一份 mapper/reducer：
  - 本地跑出的结果与集群跑出的结果一致
  - 区别只在并行度与数据分片

用法：
    python run_local.py                 # 全部阶段
    python run_local.py mr1 mr2         # 指定阶段
    python run_local.py mr4a mr4a2 mr4b mr4c
"""
import os
import shutil
import subprocess
import sys
import time

try:
    sys.stdout.reconfigure(newline="\n", encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
DATA = os.path.join(ROOT, "data")
RAW = os.path.join(DATA, "raw")
OUT = os.path.join(DATA, "out")
STREAM = os.path.join(HERE, "streaming")

ENV = dict(os.environ)
ENV["PYTHONIOENCODING"] = "utf-8"
ENV["TOTAL_GAMES"] = "3758"
ENV["MAX_DF"] = os.environ.get("MAX_DF", "800")
ENV["TOPK"] = os.environ.get("TOPK", "15")

ALL_STAGES = ["mr1", "mr2", "mr3", "mr4a", "mr4a2", "mr4b", "mr4c"]


def log(msg):
    print(msg, flush=True)


def _prepare_side_files(mapper_dir, extra_files):
    """把 side file 复制到 mapper 工作目录，等价于 hadoop 的 -file 分发"""
    for f in extra_files:
        src = os.path.join(OUT, f)
        if os.path.exists(src):
            shutil.copy(src, os.path.join(mapper_dir, f))


def run_stage(name, mapper, reducer, stdin_path, out_path, extra_files=()):
    """模拟一个 MapReduce 作业：map -> shuffle&sort -> reduce"""
    t0 = time.time()
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    workdir = os.path.dirname(mapper)
    _prepare_side_files(workdir, extra_files)
    shuffle = os.path.join(workdir, "shuffle_sort.py")
    shutil.copy(os.path.join(STREAM, "shuffle_sort.py"), shuffle)

    with open(stdin_path, "r", encoding="utf-8", errors="replace") as fin:
        p_map = subprocess.Popen(
            [sys.executable, mapper],
            stdin=fin, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=ENV, cwd=workdir)

        p_sort = subprocess.Popen(
            [sys.executable, shuffle],
            stdin=p_map.stdout, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=ENV, cwd=workdir)

        with open(out_path, "w", encoding="utf-8", newline="\n") as fout:
            p_red = subprocess.Popen(
                [sys.executable, reducer],
                stdin=p_sort.stdout, stdout=fout, stderr=subprocess.DEVNULL,
                env=ENV, cwd=workdir)
            p_red.wait()

        p_map.wait()
        p_sort.wait()

    dt = time.time() - t0
    n = 0
    if os.path.exists(out_path):
        with open(out_path, "r", encoding="utf-8", errors="replace") as f:
            n = sum(1 for _ in f)
    size = os.path.getsize(out_path) / 1024 if os.path.exists(out_path) else 0
    log("  [%-10s] %7s 行  %8.0f KB  %5.1fs -> %s"
        % (name, format(n, ","), size, dt, os.path.relpath(out_path, ROOT)))
    return n


def main():
    stages = [a.lower() for a in sys.argv[1:]] or ALL_STAGES
    for s in stages:
        if s not in ALL_STAGES:
            log("! 未知阶段: %s（可选 %s）" % (s, ", ".join(ALL_STAGES)))
            return 2

    raw_jsonl = os.path.join(RAW, "kg_games.jsonl")
    if not os.path.exists(raw_jsonl):
        log("! 未找到 kg_games.jsonl，请先运行：python hadoop/prep_jsonl.py")
        return 1

    log("=" * 72)
    log("Hadoop Streaming 本地模拟  (真实数据 / 真实 map-sort-reduce)")
    log("=" * 72)

    mr1_out = os.path.join(OUT, "mr1_clean.tsv")
    postings = os.path.join(OUT, "mr4a_postings.tsv")
    tagsize = os.path.join(OUT, "game_tagsize.tsv")

    if "mr1" in stages:
        log("\n[MR1] 数据清洗 + 按 appid 去重")
        run_stage("mr1", os.path.join(STREAM, "mr1_clean", "mapper.py"),
                  os.path.join(STREAM, "mr1_clean", "reducer.py"),
                  raw_jsonl, mr1_out)

    if "mr2" in stages:
        log("\n[MR2] 标签共现统计（购物篮分析）")
        run_stage("mr2", os.path.join(STREAM, "mr2_tag_cooccur", "mapper.py"),
                  os.path.join(STREAM, "mr2_tag_cooccur", "reducer.py"),
                  mr1_out, os.path.join(OUT, "mr2_tag_cooccur.tsv"))

    if "mr3" in stages:
        log("\n[MR3] 标签文档频次 + 关联规则（支持度/置信度/提升度）")
        run_stage("mr3-df", os.path.join(STREAM, "mr3_assoc", "mapper_tagcount.py"),
                  os.path.join(STREAM, "mr3_assoc", "reducer_tagcount.py"),
                  mr1_out, os.path.join(OUT, "tag_counts.tsv"))

        run_stage("mr3-rules", os.path.join(STREAM, "mr3_assoc", "mapper_rules.py"),
                  os.path.join(STREAM, "identity.py"),
                  os.path.join(OUT, "mr2_tag_cooccur.tsv"),
                  os.path.join(OUT, "mr3_rules.tsv"),
                  extra_files=("tag_counts.tsv",))

    if "mr4a" in stages:
        log("\n[MR4-A] 标签->游戏 倒排索引（IDF 过滤高频通用标签）")
        run_stage("mr4a", os.path.join(STREAM, "mr4a_inverted", "mapper.py"),
                  os.path.join(STREAM, "mr4a_inverted", "reducer.py"),
                  mr1_out, postings,
                  extra_files=("tag_counts.tsv",))

    if "mr4a2" in stages:
        log("\n[MR4-A2] 由倒排表重建过滤后标签数（map-only + count）")
        run_stage("mr4a2", os.path.join(STREAM, "mr4a_inverted", "tagsize_mapper.py"),
                  os.path.join(STREAM, "mr3_assoc", "reducer_tagcount.py"),
                  postings, tagsize)
        # tagsize 本身就指向 game_tagsize.tsv（reducer 端查找的文件名），无需再拷贝

    if "mr4b" in stages:
        log("\n[MR4-B] 倒排候选对生成 + Jaccard 相似度")
        run_stage("mr4b", os.path.join(STREAM, "mr4b_similarity", "mapper.py"),
                  os.path.join(STREAM, "mr4b_similarity", "reducer.py"),
                  postings, os.path.join(OUT, "mr4b_similarity.tsv"),
                  extra_files=("game_tagsize.tsv",))

    if "mr4c" in stages:
        log("\n[MR4-C] 每款游戏 Top-15 相似邻居（堆式 Top-K）")
        run_stage("mr4c", os.path.join(STREAM, "mr4c_topk", "mapper.py"),
                  os.path.join(STREAM, "mr4c_topk", "reducer.py"),
                  os.path.join(OUT, "mr4b_similarity.tsv"),
                  os.path.join(OUT, "mr4c_topk.tsv"))

    log("\n" + "=" * 72)
    log("完成。输出目录：" + os.path.relpath(OUT, ROOT))
    log("=" * 72)
    return 0


if __name__ == "__main__":
    sys.exit(main())
