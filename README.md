# 玩伴图谱 · PlayMate Graph

玩伴图谱是「大数据软件开发实践」课程项目。它用 Steam 游戏数据构建知识图谱，支持找游戏、找搭子、为多人选联机游戏，以及查看中文评论在不同方面的反馈。

本目录是项目源码和离线产物的统一入口。Windows 直接读取这里的数据，WSL 完整模式启动时会从这里同步代码和展示所需的产物。移植所需的 WSL 安装镜像和离线依赖另放在同级安装目录。

## 可以演示什么

| 功能 | 页面行为和计算依据 |
| --- | --- |
| 找游戏 | 按名称、类型、USD 预算、免费或付费、是否联机筛选。结果支持排序、分页及全量匹配统计。目录价格为采集时的快照。 |
| 相似游戏与标签推荐 | 选一款游戏或输入偏好标签。相似推荐融合 IDF 加权 Jaccard 和 MapReduce 预计算邻居，展示共享标签与推荐理由。 |
| 按玩家历史推荐 | 使用 Spark MLlib ALS 候选与图谱邻居召回，排除已玩游戏，再融合 ALS 分数、标签偏好、相似度和 PageRank。页面展示各项分数。 |
| 找搭子和一起玩什么 | 按口味、共同联机游戏和活跃度找搭子；也可选 2–4 人，从共同游戏库里推荐联机游戏，支持按平均偏好或最低成员偏好排序。 |
| 图谱社区 | 浏览游戏相似关系和 GraphFrames 标签传播发现的社区。可以旋转、缩放图谱并查看游戏详情。 |
| 模拟实时热度榜 | 单机榜支持直接演示。完整模式可另启 Spark Structured Streaming，按 60 秒窗口、5 秒滑动聚合模拟浏览、收藏、开玩事件。 |
| 中文评价与商店详情 | 可看原文、评价原因、六方面情感和 LDA 主题。已有分析直接展示；其他游戏可按需采集最多 300 条近期中文评论。详情另提供 Steam 评论及 Epic 地区价格等网络查询入口。 |

Steam 游戏、评论和目录价格来自实际采集。玩家画像、游玩交互和热度事件用于模拟演示。Epic 文字评价来源标注为 EGData 社区或 OpenCritic 媒体短评。

## 数据与实验结果

- **游戏图谱**有 3,758 款游戏、426 个标签、9,334 个节点和 165,650 条边。MapReduce 另外生成 20,815 条 Top-K 游戏相似边，供网站查询。
- **中文评论**于 2026 年 11 月 22 日验收固定样本。500 款游戏各 2,000 条简繁中文评论，共 1,000,000 条。清洗去重后，NLP 分析实际使用 816,524 条，产出 150,214 个候选证据片段。结果覆盖玩法操作、剧情叙事、画面美术、优化稳定性、服务器联机、付费性价比六个方面。
- **推荐实验**中，内容与图谱融合的 NDCG@10 为 0.1668，相比纯内容的 0.1602 有提升。同一份报告中的本地 NumPy ALS 记录为 0.1814。网站使用的 Spark ALS 产物来自另一份实验输入和划分，对应 NDCG@10 为 0.0244。两次 ALS 指标应分别解读。
- **评估边界**是，推荐实验使用合成玩家数据，中文评论样本不能代表全历史评价，方面情感模型尚无独立、人工标注的真实游戏评论集验证准确率。

原始口径和产物见 [Steam 数据集](docs/Steam数据集说明.md)、[实验与评估报告](docs/实验与评估报告.md)、[Spark ALS 指标](data/out/als_spark_prod.tsv.metrics.txt)、[500 款样本清单](docs/review-counts/2026-11-22/selection-500-2000.json)和 [NLP 验收](docs/review-counts/2026-11-22/nlp-verification.json)。

## 启动与验证

### Windows 本地预览

在本目录打开 PowerShell。已有 `.venv-local` 或 `.venv` 的同学可以直接运行最后一行。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install fastapi "uvicorn[standard]" httpx
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\start-local.ps1
```

打开 [首页](http://127.0.0.1:8010/)和 [中文评价分析](http://127.0.0.1:8010/static/review-analysis.html)。使用 API 可访问 [Swagger 文档](http://127.0.0.1:8010/docs)。本地模式直接读取 `data/out/`，无需启动 Hadoop 或重跑 Spark。端口占用时可以向脚本传入 `-Port 8012`。

Linux/macOS 可以安装相同依赖后，在项目根目录运行：

```bash
DATA_MODE=local python -m uvicorn app:app --app-dir backend --host 127.0.0.1 --port 8010
```

Git 仓库包含游戏目录、推荐与图谱产物、评论样本清单和汇总指标。原始评论（含接口探测样本）、包含原文证据的分析报告、NLP 权重和 WSL 镜像均保留在本地。只克隆仓库也能运行目录、组队、ALS 推荐和图谱页面；中文评论页面可按需采集，批量结果可按文档复现。

### WSL/HBase 完整模式

已配置 `PlayMate-Ubuntu` 和 `/home/lab/pmgvenv` 后，在项目根目录运行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\start-full.ps1
```

脚本同步代码和展示文件、等待 HBase 就绪，再启动 [完整网站](http://127.0.0.1:8011/)。访问 [健康检查](http://127.0.0.1:8011/api/health)，确认 `meta.data_mode` 是 `hbase`，且目录加载了 3,758 款游戏。HBase 提供节点和关系查询，清洗字段、交互记录和 Spark 结果仍从离线文件读取。

Spark 热度榜需另开终端运行，然后在完整网站选择「Spark 流式计算」。以下命令生成 120 批模拟事件，约运行 10 分钟。

```powershell
wsl.exe -d PlayMate-Ubuntu -u lab -- bash /home/lab/playmate/spark/run_trending.sh 120
```

首次在其他电脑使用团队的离线移植包时，请看包内的《给同学的移植说明》。已有环境的目录和诊断命令见 [WSL 部署与展示手册](docs/WSL部署与展示手册.md)。

### 测试

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

基础测试需要 `httpx`，采集测试另需 `hadoop/reviews-requirements.txt`，主题建模测试还需 `hadoop/nlp-requirements.txt`。HappyBase 和 Thrift 相关验证在完整环境中运行。检查已经生成的 500 款 NLP 结果，可以运行 `python hadoop/verify_review_nlp.py`。

## 数据流程与目录

| 位置 | 内容 |
| --- | --- |
| `backend/`、`frontend/` | FastAPI、推荐与查询接口、网页和交互脚本 |
| `hadoop/` | Steam 采集、MapReduce Streaming 和 Java 作业、中文评论采集与分析 |
| `hive/`、`hbase/` | Hive ODS/DWD/DWS/ADS 建表与统计、HBase 表结构和批量导入 |
| `spark/` | 本地 ALS 基线、Spark MLlib ALS、GraphFrames、流式热度榜及评估脚本 |
| `data/raw/` | Steam 游戏原始资料、图谱 CSV 和 Hadoop 输入 JSONL |
| `data/out/` | MapReduce、ALS、GraphFrames 与评论分析产物 |
| `data/reviews/` | 中文评论批量样本、采集进度和按需缓存，存放在本地 |
| `deploy/`、`docs/`、`tests/` | 统一启动与同步、课程文档和验证 |

常用重算命令如下。重算会更新指定输出，演示时可直接使用随目录保存的数据。

```bash
# 在项目根目录运行
python hadoop/prep_jsonl.py
python hadoop/run_local.py mr1 mr2 mr3 mr4a mr4a2 mr4b mr4c

# 在已配置 Spark 和 GraphFrames 的 WSL 项目目录中运行
bash spark/run_als.sh --input data/out/user_game.tsv --out data/out/als_spark_prod.tsv --topk 100
bash spark/run_graph.sh --edges data/out/mr4c_topk.tsv
```

Spark ALS 写出的 `als_spark_prod.tsv_dir/` 与 GraphFrames 的 `graph_analysis/pagerank/` 由网站启动时加载。中文评论采集、模型下载和复现步骤见 [中文评价分析](docs/中文评价分析说明.md)、[方面情感与主题建模](docs/ABSA与主题建模试点.md)、[按需评论分析](docs/按需评论分析.md)。其余功能说明见 [多人选游戏](docs/多人一起玩说明.md)及 [类型与价格筛选](docs/类型价格搜索说明.md)。
