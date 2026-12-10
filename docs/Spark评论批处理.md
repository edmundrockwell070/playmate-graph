# Steam 中文评论 Spark 批处理

固定样本为 500 款 Steam 游戏的简繁中文评论，每款 2,000 条。样本由已有采集结果组成，适合解释样本中的玩家反馈。游戏入选与评论采集有偏好，不能据此估计全部 Steam 游戏或玩家的口碑。

1. **读取与清洗。** Spark 按样本清单读取每款游戏的 JSONL 文件，在任务中复用现有清洗规则。保留简繁中文，统一字符和空白，按评论 ID 和同游戏内的规范化文本去重，保留可追溯的评论 ID。
2. **方面候选提取。** Spark 任务分句后识别含明确评价线索的单方面语句，覆盖玩法、剧情、画面、优化、联机、付费六类。一条评论可谈到多方面，同一方面的统计只计一次。
3. **Spark SQL 汇总。** 按 AppID 统计原始样本量、清洗后条数、简繁中文构成、Steam 推荐标签和各分组的方面候选覆盖。清洗后的记录按 AppID 哈希分桶，写入 Parquet。
4. **网页展示。** FastAPI 读取小型 JSON 快照。中文评价页展示全批样本量及当前游戏各分组的方面计数和比例，Windows 演示环境可直接读快照。

Steam 推荐标签描述整条评论，方面提及比例描述样本中可识别的评价线索。网页显示 Spark 批处理生成的 LDA 主题及代表评论，并继续读取现有 RoBERTa 情感结果。主题作业使用同一份清洗后数据。

## 实测结果

WSL 上使用 Spark 3.5.9、`local[4]`、16 个输入分区和 16 个目标 Shuffle 分区，从初始化 Spark 到成功写入 Parquet 耗时 **26.54 秒**。这一耗时来自本次运行。

| 指标 | 数量 |
| --- | ---: |
| 入选游戏 | 500 |
| 原始评论 | 1,000,000 |
| 清洗去重后 | 816,524 |
| 简体 / 繁体评论 | 761,606 / 54,918 |
| 至少有一个方面候选的评论 | 109,758 |
| 方面候选片段 | 150,214 |

逐款与现有 NLP 快照比对，清洗计数、候选片段和六个方面的评论数全部一致。HDFS 输出 `/playmate/review_warehouse/2026-11-22` 含 16 个分桶及成功标记，合计 115,685,933 字节。网页快照位于 `data/out/review_spark/summary.json`。

## 在 WSL 复现

在 WSL 的 `lab` 账户下进入能访问原始评论的项目目录。使用现有 Spark 虚拟环境和 HDFS，在新的输出目录运行：

```bash
# 启动 WSL 后等待 NameNode 正常开放写入
timeout 90 /home/lab/hadoop-3.3.6/bin/hdfs dfsadmin -safemode wait

bash spark/run_review_batch.sh \
  --selection docs/review-counts/2026-11-22/selection-500-2000.json \
  --input "$PWD/data/reviews/expanded-2026-11-14" \
  --warehouse hdfs:///playmate/review_warehouse/run-01 \
  --summary data/out/review_spark/summary.json
```

也可把 `--warehouse` 指向本地目录。复跑时用新的 Parquet 目录，一次成功写入后才更新网页快照。快速验证时可传 `--games 5` 和单独的仓库及快照路径。WSL 完整模式会从工作区同步网页快照。

默认用 Spark `local[4]` 和 16 个目标分区，实际输入分区数、版本、运行模式与从启动到 Parquet 写完的时间保存在快照中。这个配置验证单机并行 Spark 作业和 HDFS 写入。

## LDA 主题建模试跑

Spark 从 HDFS Parquet 筛选试跑游戏，按 AppID 分区，恢复原分析器按评论 ID 哈希的处理顺序。每款游戏在一个 Python 任务内分别对推荐和不推荐评论训练，直接复用原有 jieba 分词、scikit-learn 词表和 LDA、主题归组阈值及代表评论逻辑。每个 Python 进程使用一个计算库线程。本次在 WSL 的 `local[4]` 模式试跑。

2026 年 11 月 23 日用 CS2、赛博朋克 2077、星露谷物语、Rust、文明 VI、传送门和传送门 2 试跑了 **9,842 条**清洗后的评论。14 个分组的输出与 WSL 串行对照和原有单机快照均完全一致，包括主题词、归组数量、代表评论，以及两个样本不足或有效词汇不足分组的状态。

| 同一批数据的阶段 | 耗时 |
| --- | ---: |
| WSL 串行主题分析 | 5.125 秒 |
| Spark `local[4]` 并行主题分析 | 3.058 秒 |
| Spark 启动、读 Parquet 和准备分组 | 6.992 秒 |

主题分析阶段实测加速 **1.68 倍**。启动和数据准备单独计时，因此该倍率仅适用于本次试跑的主题分析阶段。

在项目目录中执行以下命令。新建的虚拟环境只安装 LDA 依赖，沿用现有 PySpark 发行版的 `spark-submit`。

```bash
/home/lab/pmgvenv/bin/python -m venv /home/lab/pmg-review-topics
/home/lab/pmg-review-topics/bin/python -m pip install -r spark/review-topics-requirements.txt

bash spark/run_review_topics.sh \
  --warehouse hdfs:///playmate/review_warehouse/2026-11-22 \
  --appids 730 1091500 413150 252490 289070 400 620 \
  --benchmark --reference data/out/review_nlp \
  --out data/out/review_spark/topics-pilot.json
```

`--benchmark` 在同一台机器和同一 Python 环境对同一批已准备好的评论做串行对照。报告分开记录 Spark 启动与数据准备、串行分析、Spark 并行分析的耗时。Spark 并行耗时包括任务调度及取回输出。`--reference` 逐分组比对既有 NLP 快照。试跑 JSON 同时保存每款游戏的主题词、归组数量和代表评论。

## 全量 LDA 复现与发布

使用同一批 500 款游戏和清洗后的 HDFS Parquet。Bash 的 `time` 记录启动脚本到作业退出的总墙钟时间。

```bash
manifest=docs/review-counts/2026-11-22/selection-500-2000.json
warehouse=hdfs:///playmate/review_warehouse/2026-11-22
time bash spark/run_review_topics.sh --warehouse "$warehouse" --selection "$manifest" \
  --partitions 32 --reference data/out/review_nlp \
  --out data/out/review_spark/topics-full-candidate.json

time bash spark/run_review_topics.sh --warehouse "$warehouse" --selection "$manifest" \
  --partitions 32 --serial-only --reference data/out/review_nlp \
  --out data/out/review_spark/topics-full-serial.json

python3 -B spark/publish_review_topics.py \
  --candidate data/out/review_spark/topics-full-candidate.json \
  --selection "$manifest" --reference data/out/review_nlp \
  --out data/out/review_spark/topics.json
```

发布程序独立核对清单覆盖、各游戏的清洗后评论数及两组主题输出，全部一致后才原子替换网页使用的快照。串行对照也使用 Spark 准备相同的输入，再将游戏依次交给同一个 Python 进程建模；分别记录建模时间、串行阶段总耗时以及完整作业墙钟时间。

网站按游戏读取已发布的主题，方面情感和原文证据继续从现有 NLP 快照读取。Spark 主题快照缺失、不可读取或样本数不符时，页面保留对应游戏的单机主题。全量结果和耗时对比见 [实验与评估报告](实验与评估报告.md#81-steam-中文评论-lda-全量耗时与一致性)。
