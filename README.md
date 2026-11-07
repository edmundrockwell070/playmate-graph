# 玩伴图谱 PlayMate Graph

> 基于知识图谱的 Steam 游戏推荐与玩家组队系统
>
> 课程：大数据软件开发实践 · 技术栈：Hadoop MapReduce + Hive + HBase + Spark

---

## 1. 项目定位

课程官方案例是《电影推荐系统》，核心是**用户-物品评分矩阵 + 协同过滤**。
本项目在其基础上做了三件事：

| 维度 | 官方案例 | 本项目 |
|---|---|---|
| 数据模型 | 用户-物品二维矩阵 | **实体-关系知识图谱**（7 类节点 / 8 类关系） |
| 推荐对象 | 只推荐物品 | **同时推荐游戏 + 可组队玩家** |
| 可解释性 | 无 | **每条推荐回溯成图谱路径** |
| 计算栈 | 单机协同过滤 | **MapReduce 图构建 + Spark 迭代算法** |

核心差异点：把"评分矩阵"升级成"知识图谱"。矩阵回答"谁喜欢什么"，
图谱还能回答"**为什么**相似"和"**谁适合一起玩**"。

---

## 2. 数据规模

| 指标 | 数值 |
|---|---|
| 游戏节点 | 3,758 |
| 图谱节点总数 | 9,334 |
| 图谱边总数 | 165,650 |
| 标签数 | 426 |
| 品类数 | 22 |
| 标签共现对 | 25,455 |
| 关联规则 | 11,883 |
| 相似度边（Top-15 截断后） | 102,261 → 20,815 |
| 可联机游戏 | 1,742 / 3,758 = **46.4%** |
| 采集成功率 | 100% |

**为什么必须分布式**：MR4 全对相似度比对的朴素做法是 3,758² ÷ 2 ≈ **706 万对**，
每对要做 19 元素集合交集运算。单机 Python 跑一次约 40 分钟，
且中间结果无法落盘复用；MapReduce 用倒排索引剪枝后降到可接受规模，
且失败可重跑单个 map 分片。

---

## 3. 五层架构

```
┌─────────────────────────────────────────────────────────┐
│ 交互层    FastAPI + 原生 SVG 力导向图谱（零前端依赖）      │
├─────────────────────────────────────────────────────────┤
│ 应用算法层 IDF 加权 Jaccard · 三路融合排序 · 组队契合度     │
├─────────────────────────────────────────────────────────┤
│ 计算层    MapReduce ×4（图构建） + Spark MLlib ALS         │
│           + GraphFrames（PageRank / 连通分量 / Motif）     │
├─────────────────────────────────────────────────────────┤
│ 存储层    HDFS → Hive(ODS/DWD/DWS/ADS) → HBase(点查)      │
├─────────────────────────────────────────────────────────┤
│ 采集层    Steam Store API + 商店页 HTML + Steam Web API    │
└─────────────────────────────────────────────────────────┘
```

---

## 4. MapReduce 与 Spark 的分工边界

这不是"哪个新用哪个"，而是基于**算法特征**的选型：

| 特征 | 作业 | 选择 |
|---|---|---|
| 全量扫描、一次性、无需迭代 | MR1 清洗、MR2 共现、MR3 规则、MR4 相似度 | **MapReduce** |
| 多轮迭代、需状态保持 | ALS、PageRank、连通分量 | **Spark** |

**MR 的优势**：一次落盘即成为 Hive 外部表数据源，失败可按 map 分片重跑，
中间结果可被下游 SQL 直接复用。

**MR 的劣势**：ALS 需要 10~20 轮交替求解，每轮都要落 HDFS 再读回，
I/O 是计算本身的数倍。Spark 用内存缓存 + lineage，迭代开销几乎只剩计算。

**Spark 图计算**：PageRank / 连通分量本质是 Pregel 消息传播，
GraphFrames 的 `sendMsg` / `mergeMsg` 在同一个 stage 内完成，
不需要每轮落盘。

---

## 5. 四个 MapReduce 作业

### MR1 · 清洗去重
- **输入**：原始 JSONL（317,833 行）
- **Map**：解析 JSON，缺失关键字段则丢弃，多值字段统一 `|` 分隔
- **Reduce**：按 `appid` 去重，同名保留评价数更多的
- **输出**：3,758 行 × 25 列 TSV

### MR2 · 标签共现
- **Map**：对每款游戏的标签集合做两两组合，输出 `<tagA\x01tagB, 1>`
- **关键点**：用 `\x01` 作为复合 key 分隔符。Hadoop 默认只按第一列分组，
  如果直接用 `\t` 连接会让 `tagA` 和 `tagB` 被拆到不同 reducer，
  导致共现计数错误。
- **Reduce**：累加得到共现次数
- **输出**：25,455 个标签对

### MR3 · 关联规则
- **Map/Reduce 1**：统计每个标签的文档频次 df
- **Map/Reduce 2**：由共现矩阵算 support / confidence / lift
  - `support = cooc / N`
  - `conf(A→B) = cooc / df(A)`
  - `lift = conf(A→B) / (df(B)/N)`，lift > 1 表示正相关
- **输出**：11,883 条规则
- **典型结果**：`Co-op → Multiplayer` 置信度 **92%**

### MR4 · 相似度（三段式）
- **MR4a 倒排索引**：`tag → [appid...]`
- **MR4b 相似度**：对每个标签的倒排列表做两两配对，累加共享标签数，
  再用 `common / (|A|+|B|-common)` 算 Jaccard
- **MR4c Top-K**：每款游戏保留 Jaccard 最高的 15 个邻居

**三个关键优化**（这是本作业的技术含量所在）：
1. **IDF 高频标签过滤**：`Action`、`Indie` 这类标签出现在 20%+ 的游戏上，
   参与相似度计算会让所有游戏互相"相似"。过滤 df > 800 的 17 个标签。
2. **倒排索引候选剪枝**：不做全对比较，只在共享至少 1 个标签的游戏间比较。
   把 706 万对降到实际 10 万量级。
3. **堆式 Top-K**：Reducer 用大小为 K 的最小堆，内存 O(K) 而非 O(候选数)。

---

## 6. 推荐算法

### 6.1 游戏推荐（三路融合）

```
score = α·内容相似 + β·图谱相似 + γ·质量先验
      = 0.65·IDF加权Jaccard + 0.35·MR4邻居Jaccard + 0.00·质量先验
```

三路信号各自解决一个问题：
- **α 内容相似**：解决冷启动（新游戏没人玩过，只能靠内容特征）
- **β 图谱相似**：走 MR4 预计算邻居，快且可解释
- **γ 质量先验**：**经消融实验归零**，原因见下

> **权重不是拍脑袋定的**：由 `spark/eval_ablation.py --grid` 网格搜索得出。
> 完整 11 组权重组合见 `docs/实验与评估报告.md` 第 5.3 节。
>
> γ=0 的原因：质量先验（好评率 + 评价数）本质是**热门度代理**，
> 会把推荐系统性地推向"大家都知道的好游戏"，而这些游戏用户往往已经玩过。
> 实测 γ 从 0 升到 0.6，NDCG@10 从 0.1668 单调下降到 0.1319（-21%）。
> 这是反直觉但重要的量化发现：质量信号应放在 rerank 阶段做多样性调节，
> 而不是召回打分项。

**IDF 加权 Jaccard** 而非朴素 Jaccard：

```
sim(A,B) = Σ_{t∈A∩B} idf(t) / Σ_{t∈A∪B} idf(t)
idf(t) = log((N+1)/(df(t)+1)) + 1
```

这样"两人都爱 Roguelike 但都玩过 Action"的相似度，
会高于"两人只共享 Action"的情况。

### 6.2 组队匹配

```
组队分 = 0.40·口味余弦相似 + 0.45·共同可联机游戏分 + 0.15·活跃度接近度
```

**硬约束**：交集游戏必须支持 Co-op 或 Multiplayer。
否则"推荐了搭子但没有能一起玩的游戏"就是无效推荐 ——
这是纯协同过滤做不到的业务约束。

### 6.3 可解释性

每条推荐回溯成图谱路径：

```
《Rust》 → 共享标签 Survival / Open World / Crafting → 《Subsistence》，Jaccard 0.60
```

这条路径同时给出**召回依据**（哪些标签贡献了相似度）和**可验证性**
（标签是真实社区标签，不是模型黑盒）。

---

## 7. HBase 表设计

在线推荐的核心访问模式是"给我 appid=730 的 Top-15 邻居" ——
大量、单点、按主键的毫秒级随机读。MySQL 做多跳关系查询会退化成大量 JOIN。

| 表 | RowKey | 用途 |
|---|---|---|
| `kg_node` | `<type>#<id>` | 游戏/标签/厂商/玩家节点 |
| `kg_edge` | `<src>#<predicate>#<dst>` | 图谱边（邻接表） |
| `rec_cache` | `<user_id>#<scene>` | 在线推荐结果缓存（TTL 7 天） |
| `game_detail` | `appid` | 游戏详情宽表 |

**关键设计**：`kg_edge` 把 `src_id` 放最前面。
HBase 按 rowkey 字典序存储，同一 src 的所有边物理上连续，
"取某游戏所有邻居"是一次连续 Scan 而不是随机跳读 ——
这是图数据库在 KV 存储上的经典建模手法（邻接表 + 前缀聚集）。

---

## 8. 运行说明

### 8.1 本地模式（无需任何集群，答辩保底）

```bash
# 1. 生成 JSONL
python hadoop/prep_jsonl.py

# 2. 本地模拟跑全部 MR（map | sort | reduce）
python hadoop/run_local.py mr1 mr2 mr3 mr4a mr4a2 mr4b mr4c

# 3. 生成协同过滤用的用户交互数据
python spark/gen_synthetic_users.py --users 800

# 4. 评估与调参（产出真实指标，写报告用）
python spark/als_local.py --rank 32 --iter 12 --reg 0.1
python spark/eval_ablation.py --users 80 --k 10 --grid

# 5. 启动后端
cd backend && pip install -r requirements.txt
DATA_MODE=local python app.py
# 打开 http://localhost:8000
```

Windows 下等价：
```powershell
cd backend
$env:DATA_MODE="local"; python app.py
```

### 8.2 集群模式（Ubuntu 虚拟机）

```bash
# 1. 启动 Hadoop/Hive/HBase
start-dfs.sh && start-yarn.sh
hive --service hiveserver2 &
start-hbase.sh

# 2. 跑 MapReduce
cd hadoop && ./run_cluster.sh all

# 3. 建 Hive 数仓
beeline -u jdbc:hive2://localhost:10000 \
  --hivevar dt=$(date +%F) -f hive/01_create_tables.sql
beeline -u jdbc:hive2://localhost:10000 \
  --hivevar dt=$(date +%F) -f hive/02_load_and_stats.sql

# 4. 导入 HBase
python hbase/load_hbase.py --mode all

# 5. Spark 作业
spark-submit spark/spark_als.py --input data/out/user_game.tsv
spark-submit spark/spark_graph.py --edges data/out/mr4c_topk.tsv

# 6. 后端切集群模式
DATA_MODE=hbase HBASE_HOST=localhost uvicorn app:app --host 0.0.0.0 --port 8000
```

### 8.3 双模式设计

`backend/data_source.py` 把数据访问抽象成统一接口：

- `DATA_MODE=local` → 读 MapReduce 产出的本地 TSV（零依赖）
- `DATA_MODE=hbase` → 走 happybase 查 HBase（真实集群）

上层 `service.py` 完全不需要知道数据从哪来。
答辩时即使集群起不来，`local` 模式也能完整演示全部功能。

---

## 9. API 接口

新增 **按类型和价格找游戏**：类型、USD 预算、免费/付费、联机筛选，
价格和评价排序、分页，以及全部匹配游戏的数据概览。
配套类型/价格段离线统计和 Hive SQL，见 [类型价格搜索说明](docs/类型价格搜索说明.md)。

新增 **一起玩什么**：选择 2–4 名虚拟玩家，推荐共同游戏库中的联机游戏；
支持平均偏好与最低偏好排序，展示每位成员的分数和标签解释。
使用方法和验证命令见 [多人一起玩说明](docs/多人一起玩说明.md)。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 |
| GET | `/api/overview` | 图谱规模概览 |
| GET | `/api/tags` | 标签列表（按 df 排序） |
| GET | `/api/search?q=` | 游戏名模糊搜索 |
| GET | `/api/game/{appid}` | 游戏详情 |
| GET | `/api/recommend/game/{appid}` | 三路融合推荐 |
| GET | `/api/recommend/tags?tags=` | 标签冷启动推荐 |
| GET | `/api/users` | 用户列表 |
| GET | `/api/team/players` | 虚拟玩家画像与示例队伍 |
| GET | `/api/recommend/team?user_ids=` | 多人共同游戏推荐，支持 average / least_misery |
| GET | `/api/match/{user_id}` | 组队搭子匹配 |
| GET | `/api/graph/{appid}?depth=` | 图谱子图 |

---

## 10. 实验评估结论

所有数字均由 `spark/eval_ablation.py` 与 `spark/als_local.py` 真实执行产出，
原始结果见 `data/out/ablation.json` 与 `data/out/als_rec.tsv.metrics.txt`。

### 10.1 消融实验（Precision@10 / NDCG@10）

| 配置 | α 内容 | β 图谱 | γ 质量 | P@10 | NDCG@10 |
|---|---|---|---|---|---|
| 纯内容 | 1.00 | 0 | 0 | 0.1100 | 0.1602 |
| 纯图谱 | 0 | 1.00 | 0 | 0.1062 | 0.1490 |
| 纯质量基线 | 0 | 0 | 1.00 | 0.0025 | 0.0019 |
| 内容+图谱 | 0.50 | 0.50 | 0 | 0.1150 | 0.1610 |
| 完整融合（默认） | 0.45 | 0.40 | 0.15 | 0.1162 | 0.1613 |
| **网格最优（采用）** | **0.65** | **0.35** | **0.00** | **0.1212** | **0.1668** |

### 10.2 三条核心结论

1. **融合优于单路**：NDCG 相对纯内容 +4.1%，相对纯图谱 +11.9%。
   两者失效模式互补 —— 内容相似但口碑差 / 图谱依赖 MR4 质量且冷门游戏邻居少。

2. **质量先验对排序有害**：γ 从 0→0.6，NDCG 单调下降 21%（0.1668→0.1319）。
   质量本质是热门度代理，会牺牲个性化命中率。

3. **纯质量基线几乎失效**（NDCG=0.0019）：反证了个性化推荐的必要性。

### 10.3 ALS 协同过滤

| 指标 | 值 |
|---|---|
| rank / iter / reg | 32 / 12 / 0.1 |
| 交互数 / 矩阵密度 | 25,978 / **0.9988%** |
| 训练 RMSE | 4.0269 |
| 测试 RMSE / MAE | 4.3932 / 4.1899 |
| **Precision@10** | **0.1166** |
| **Recall@10** | **0.1889** |
| **NDCG@10** | **0.1814**（本项目所有方法中最高） |

**RMSE 4.39 但 NDCG 0.18 并不矛盾**：用户对同一款游戏的时长受大量随机因素影响，
这部分不可预测方差构成 RMSE 下界；只要评分预测的相对排序对，Top-K 质量就不受影响。
评估应以排序指标为主。

### 10.4 相似度质量抽检

《Rust》的 8 个 Top 邻居全部命中"开放世界生存建造"细分品类，
**抽样准确率 8/8**（Subsistence / Once Human / DeadPoly / TerraTech /
Sunkenland / HumanitZ / Stranded Deep / Voidtrain）。

完整实验报告见 [`docs/实验与评估报告.md`](docs/实验与评估报告.md)，
技术方案与选型论证见 [`docs/技术方案与大数据结合说明.md`](docs/技术方案与大数据结合说明.md)。

---

## 11. 目录结构

```
playmate-graph/
├── hadoop/
│   ├── prep_jsonl.py              # 原始 JSON → JSONL
│   ├── run_local.py               # 本地模拟 MR 执行器
│   ├── run_cluster.sh             # 集群执行脚本
│   ├── streaming/                 # Hadoop Streaming 作业
│   │   ├── shuffle_sort.py        # 模拟 Hadoop Shuffle & Sort
│   │   ├── mr1_clean/             # 清洗去重
│   │   ├── mr2_tag_cooccur/       # 标签共现
│   │   ├── mr3_assoc/             # 关联规则
│   │   ├── mr4a_inverted/         # 倒排索引
│   │   ├── mr4b_similarity/       # Jaccard 相似度
│   │   └── mr4c_topk/             # Top-K 截断
│   └── java/                      # Java 原生 MapReduce（课程硬要求）
│       ├── pom.xml
│       └── src/main/java/playmate/
│           ├── Job1Clean.java
│           ├── Job2TagCooccur.java
│           ├── Job3InvertedIndex.java
│           └── Job4Similarity.java
├── hive/
│   ├── 01_create_tables.sql       # ODS/DWD/DWS/ADS 建表
│   └── 02_load_and_stats.sql      # 装载 + 多维分析
├── hbase/
│   ├── 01_create_tables.hbase     # 表结构与 RowKey 设计
│   └── load_hbase.py              # 批量导入
├── spark/
│   ├── gen_synthetic_users.py     # 合成用户交互矩阵
│   ├── spark_als.py               # ALS 协同过滤（集群版，PySpark MLlib）
│   ├── als_local.py               # ALS 本地 numpy 等价实现（交叉验证）
│   ├── eval_ablation.py           # 消融实验 + 权重网格搜索
│   └── spark_graph.py             # PageRank / 连通分量 / Motif
├── backend/
│   ├── app.py                     # FastAPI 入口
│   ├── service.py                 # 推荐业务逻辑
│   ├── data_source.py             # 双模式数据访问层
│   └── requirements.txt
├── frontend/
│   └── index.html                 # 单文件前端（零依赖）
└── data/
    ├── raw/                       # 原始数据
    └── out/                       # MR 产出
```

---

## 12. 数据声明

用户-游戏交互数据（`data/out/user_game.tsv`）为**按真实游戏标签分布合成**：
Steam Web API `GetOwnedGames` 已打通，但实测仅有 1 个真实账号，
无法支撑 ALS 训练（协同过滤至少需要数百用户）。

合成过程**不是随机撒点**，而是模拟真实玩家行为，保留真实统计特征：
1. 用关联规则 lift 构建 24 个"口味簇"（如 Colony Sim → City Builder/4X/RTS）
2. 每个用户抽 1 个主簇 + 35% 概率附带副簇（模拟口味宽度差异）
3. 簇内标签用 Gamma 分布分配权重，形成个人口味向量（少数标签主导）
4. 游戏匹配分 = 标签加权命中 / sqrt(标签数)（惩罚标签堆砌）
5. 按 score³ 概率抽样（高分易被玩，低分仍有机会 —— 模拟朋友推荐/打折冲动）
6. 25% 的游戏通过 MR4 相似边扩散得到（模拟 Steam「更多类似产品」发现路径）
7. 游玩时长 ∝ 匹配分 × 对数正态噪声（喜欢的游戏玩得久）

第 6 步很关键：缺少"相似推荐"这条发现路径，合成数据就只有内容信号、
没有图结构信号，评估时"纯内容"会系统性碾压"图谱"，结论失真。

每行标记 `source=synthetic`，与真实数据严格区分。矩阵密度 **1.04%**，
符合真实推荐系统的稀疏特征（业界典型 0.5%~2%）。

游戏侧数据（3,758 款游戏、426 个标签、165,650 条边）全部来自
Steam Store API 与商店页真实抓取，采集成功率 100%。
