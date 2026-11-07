# WSL2 部署与展示手册

> 本机已完成全部安装并验证通过。本文档记录**当前实际状态**和**日常操作方式**。

---

## 一 · 当前环境状态（已就绪）

| 项目 | 状态 |
|---|---|
| WSL 发行版 | Ubuntu 24.04，systemd 已启用 |
| Java | OpenJDK 1.8.0_504（Hadoop 官方推荐版本） |
| Hadoop | 3.3.6 伪分布式，安装在 `/home/lab/hadoop-3.3.6` |
| Hive | 3.1.3，`/home/lab/apache-hive-3.1.3-bin`，Derby 元数据 |
| HBase | 2.4.18，`/home/lab/hbase-2.4.18`，HDFS 后端 |
| sshd | 已启用并开机自启，本机免密登录已配好 |
| HDFS | `hdfs://localhost:9000`，NameNode Web `:9870` |
| YARN | ResourceManager `:8088`，1 个 NodeManager |
| HBase Master | Web `:16010` |
| 项目目录 | `/home/lab/playmate`（ext4，**不要跑在 /mnt/c**） |
| Python venv | `/home/lab/pmgvenv`（fastapi + uvicorn） |
| 数据 | HDFS `/playmate/*` 8 个目录全部产出，本地 `data/out/*.tsv` 已导出 |

**8 个 MapReduce 阶段全部跑通，行数与本地基线逐项一致：**

| 阶段 | HDFS 目录 | 行数 | 基线 | 一致 |
|---|---|---|---|---|
| MR1 清洗 | `/playmate/clean` | 3,758 | 3,758 | ✅ |
| MR2 共现 | `/playmate/cooc` | 25,455 | 25,455 | ✅ |
| MR3a 标签df | `/playmate/tag_df` | 426 | 426 | ✅ |
| MR3b 规则 | `/playmate/rules` | 11,883 | 11,883 | ✅ |
| MR4a 倒排 | `/playmate/postings` | 409 | 409 | ✅ |
| MR4a2 规模 | `/playmate/tagsize` | 3,722 | 3,722 | ✅ |
| MR4b 相似对 | `/playmate/sim` | 16,050 | 16,050 | ✅ |
| MR4c TopK边 | `/playmate/topk` | 20,815 | 20,815 | ✅ |

**Java 原生版同步跑通**（`j_` 前缀目录），5 个阶段与 Streaming 逐项一致：
`j_clean 3758` / `j_cooc 25455` / `j_postings 409` / `j_sim 16050` / `j_topk 20815`

**Hive 数仓交叉验证**：`dws_tag_stat` 算出 426 个标签，与 MR3a 一致。
**HBase 交叉验证**：`games` 3,758 行、`game_tag` 72,072 行，与 Hive `dwd_*` 一致。

---

## 二 · 日常操作（三条命令）

### 1. 进入 WSL

```powershell
wsl -d Ubuntu-24.04
```

### 2. 启动 Hadoop（已设开机自启，通常自动运行）

```bash
# 检查状态
systemctl is-active hadoop-namenode hadoop-datanode hadoop-resourcemanager hadoop-nodemanager

# 如未启动
sudo systemctl start hadoop-namenode hadoop-datanode hadoop-secondarynamenode
sudo systemctl start hadoop-resourcemanager hadoop-nodemanager

# 验证
jps        # 应有 5 个进程
yarn node -list    # 应有 1 个 RUNNING 节点
```

### 3. 启动网页后端

```bash
cd ~/playmate/backend
~/pmgvenv/bin/python app.py
```

然后在 **Windows 的浏览器**打开：

```
http://localhost:8000
```

> WSL2 带 localhost 转发，**不需要配端口转发、不需要查 IP**。
> 这是 WSL 方案比 VMware 省事的关键点。

---

## 三 · 答辩演示动线

### 演示前 3 分钟检查

```bash
# 1) Hadoop 活着
jps
yarn node -list | tail -2

# 2) HDFS 数据在
hadoop fs -ls /playmate

# 3) 起后端
cd ~/playmate/backend && ~/pmgvenv/bin/python app.py
```

### 演示顺序

**① 首页统计栏**（Windows 浏览器 `localhost:8000`）

> "3,758 款游戏 / 426 个标签 / 20,815 条相似边 / 11,883 条关联规则 / 46.35% 可联机。
> 游戏侧数据全部来自 Steam 真实抓取，采集成功率 100%。"

**② 搜索 Rust → 生成推荐**

点页面上的「试试 Rust」按钮，渲染出 Top 12 推荐。

> "推荐不是靠热门度推的。这是 α 内容相似（IDF 加权 Jaccard，0.65）
> + β 图谱相似（MapReduce 预计算 Top-K 边，0.35）的融合结果。
> γ 质量权重实验证实为 0 最优——因为好评率本质是热门度代理，
> 加进去反而让 NDCG 下降 21%。"

**③ 图谱页**：点进任意游戏的图谱视图

> "绿色标签是与种子共享的标签，这就是可解释性的来源——
> 每条推荐都能回溯成具体的图谱路径，而不是黑盒输出。"

**④ 终端展示 MapReduce 校验**（切到 WSL 终端）

```bash
cd ~/playmate && bash hadoop/run_cluster.sh smoke
```

> "8 个阶段的行数与本地模拟逐项完全一致。证明作业逻辑与运行环境无关，
> 这是分布式实现正确性的最直接证据。"

**⑤ HDFS Web UI**（Windows 浏览器 `localhost:9870`）

点 Utilities → Browse the file system → `/playmate`

> "8 个目录对应 8 个 MR 阶段，每个都能单独重跑，失败可按阶段定位。"

**⑥ YARN 作业历史**（Windows 浏览器 `localhost:8088`）

> "这里能看到每个作业的 map/reduce 任务数、耗时、容器分配情况。"

### 答辩话术要点

| 可能被问 | 回答 |
|---|---|
| 为什么用 HDFS 不用本地文件 | MR 的输入输出天然是 HDFS；且 8 个阶段的中间结果需要按阶段重跑，HDFS 目录结构对应阶段边界 |
| 数据量这么小为什么要分布式 | 架构目的是证明**可扩展性**——同一套代码换 TB 级数据不用改。3,758 是样本规模，不是架构上限 |
| IDF 过滤阈值怎么定的 | MAX_DF=800 是从 `dws_tag_stat` 的 df_ratio 分布反推的，不是拍脑袋。不过滤 Singleplayer/Action 这类通用标签，推荐会退化成随机 |
| 用户数据是真实的吗 | Steam API 只打通 1 个真实账号。用户侧按真实标签分布合成，每行标 `source=synthetic`。**游戏侧全部真实** |
| 为什么同时有 Streaming 和 Java MR | Streaming 用于快速验证算法逻辑；Java 原生版是课程硬性要求。两者在同一数据上跑出行数一致，证明算法实现正确、与框架无关 |

---

## 四 · 已修复的坑（避免重复踩）

安装过程中遇到的真实故障，已全部修好并固化进脚本。

### 1. systemd 托管 Hadoop（最关键）

**现象**：YARN 时好时坏，ResourceManager 刚起来就消失。
**原因**：`yarn-daemon.sh` / `hdfs --daemon` 启动的进程挂在 `wsl.exe` 会话下。会话一结束（或被 kill），整个进程树被连带杀掉。
**解法**：用 systemd unit 托管 5 个守护进程，已设开机自启。

```bash
systemctl status hadoop-namenode    # 查看状态
journalctl -u hadoop-namenode -n 30 # 看日志
```

### 2. `HADOOP_CLASSPATH=.../*` 通配符必须移除

**现象**：`hadoop jar streaming.jar -D ...` 报 `ClassNotFoundException: -D`。
**原因**：通配符被 hadoop 脚本展开成上百个 jar 拼进 classpath，`-D` 被当成主类名。
**解法**：已从 `/etc/profile.d/hadoop.sh` 移除该变量。**不要加回去。**

### 3. `-cmdenv` 必须放参数末尾

**现象**：MR3b/MR4a/MR4c 报 `Unrecognized option: -files`。
**原因**：`-cmdenv` 只吃一个 token，紧跟其后的 `-files` 被当成它的值吞掉。
**解法**：脚本里已把 `-cmdenv` 全部移到 `-output` 之后。

### 4. `-files` 必须用绝对路径

**现象**：`FileNotFoundException: File streaming/mr1_clean/mapper.py does not exist`（即使 cwd 正确）。
**解法**：`files_arg()` 函数统一拼 `$HERE` 前缀。传绝对路径后 Hadoop 仍按 basename 建符号链接，mapper 里写 `python3 mapper.py` 照样能用。

### 5. `hadoop jar` 不能替换成 `java RunJar`

尝试绕过问题 2 时踩过：`RunJar` + `HadoopStreaming` 不接受 `-D`；`StreamJob` 没有 main 方法。
**正解**：修好环境变量后，用标准 `hadoop jar` 即可。

### 6. `.bashrc` 的 `return` 拦截非交互 shell

**现象**：`bash -c "hadoop version"` 报 command not found。
**原因**：Ubuntu 的 `.bashrc` 开头有 `case $- in *i*) ;; *) return;; esac`，非交互 shell 直接返回。
**解法**：环境变量写到 `/etc/profile.d/hadoop.sh`，并在 `/usr/local/bin` 建包装脚本（不是软链——软链会让 `$0` 推导出的 `../libexec` 路径错位）。

### 7. 项目不能跑在 `/mnt/c`

HDFS 数据目录、项目运行目录必须在 ext4（`/home/lab`）。`/mnt/c` 上会有权限和性能问题。
代码同步用 `rsync -a --exclude=__pycache__`。

---

## 五 · 常用命令速查

```bash
# ---- Hadoop 服务 ----
systemctl status hadoop-namenode hadoop-resourcemanager
sudo systemctl restart hadoop-resourcemanager hadoop-nodemanager
jps
yarn node -list

# ---- MapReduce ----
cd ~/playmate
bash hadoop/run_cluster.sh env       # 环境自检
bash hadoop/run_cluster.sh smoke     # 行数校验（答辩必用）
bash hadoop/run_cluster.sh mr1       # 单跑某阶段
bash hadoop/run_cluster.sh all       # 全跑
bash hadoop/run_cluster.sh export    # 导出到 data/out
bash hadoop/run_cluster.sh fix-yarn  # YARN 异常时修复

# ---- HDFS ----
hadoop fs -ls /playmate
hadoop fs -cat /playmate/topk/part-* | head
hadoop fs -du -h /playmate

# ---- Hive ----
hive --database playmate --hiveconf hive.exec.mode.local.auto=false \
  -e "SELECT tag, df FROM dws_tag_stat ORDER BY df DESC LIMIT 10;"

# ---- HBase ----
start-hbase.sh
hbase shell    # get 'games','10' / scan 'game_tag',{STARTROW=>'Co-op|',STOPROW=>'Co-op|',LIMIT=>5}

# ---- 后端 ----
cd ~/playmate/backend && ~/pmgvenv/bin/python app.py
curl -s localhost:8000/api/overview

# ---- Web UI（Windows 浏览器）----

# HDFS      http://localhost:9870
# YARN      http://localhost:8088
# HBase     http://localhost:16010
# 应用      http://localhost:8000
```

---

## 六 · 故障排查

| 现象 | 原因 | 解决 |
|---|---|---|
| `yarn node -list` 报 Connection refused | RM 没起来 | `sudo systemctl restart hadoop-resourcemanager hadoop-nodemanager` |
| 服务 active 但端口不通 | 端口被占 | `ss -lntp \| grep 8088` |
| `hadoop: command not found` | 环境变量没加载 | 检查 `/etc/profile.d/hadoop.sh` 和 `/usr/local/bin/hadoop` |
| MR 报 `ClassNotFoundException: -D` | 有 HADOOP_CLASSPATH 通配符 | 从 profile.d 移除 |
| MR 报 `Unrecognized option: -files` | `-cmdenv` 位置不对 | 移到参数末尾 |
| MR 报 `FileNotFound: streaming/...` | `-files` 用了相对路径 | 用 `files_arg` 包一层 |
| 网页能开但无数据 | `data/out` 缺文件 | `bash hadoop/run_cluster.sh export` |
| 网页打不开 | 后端没起 | `curl localhost:8000/api/health` |
| WSL 重启后服务没起 | 开机自启未生效 | `wsl --shutdown` 后重进；或手动 `systemctl start` |
| Hive 报 `return code 2 from MapRedTask` 且 `HDFS Read: 0` | `hive.exec.mode.local.auto=true` 与 YARN 冲突 | 加 `--hiveconf hive.exec.mode.local.auto=false` |
| HBase Master 起来就退出，`object is not an instance of declaring class` | HBase 继承 Hadoop 全部 jar，依赖版本冲突 | `export HBASE_DISABLE_HADOOP_CLASSPATH_LOOKUP=true` |
| Java MR 报 `FileNotFoundException`，路径是 `hdfs://...` | 用 `getCacheFiles()` 拿到 HDFS URI 当本地路径 | 改 `getLocalCacheFiles()`，返回 `Path[]` |
| Java `j_topk` 为 0 行 | `TopKMapper` 按 4 列解析，实际是 3 列 + `\x01` 复合 key | 按 3 列解析后拆 `\x01` |
| 联机率算出来是 27.97% 而非 46.35% | coop 列取错（正确是索引 24，不是 21） | 25 列末尾 5 列都是布尔标志，用组合枚举反推 |

---

## 七 · 已完成的全套组件

以下全部**已安装并验证通过**，不再是待办项。

### 7.1 Java 原生 MapReduce

```bash
cd ~/playmate/hadoop/java
bash build.sh --no-maven        # javac + fat jar，无需 Maven
cd ~/playmate && bash hadoop/run_cluster.sh java
```

产物 `hadoop/java/target/playmate-mr.jar`（304 KB，已内嵌 gson）。

5 个阶段与 Streaming 版**逐项完全一致**：

| 阶段 | Java | Streaming |
|---|---|---|
| 清洗 | 3,758 | 3,758 |
| 共现 | 25,455 | 25,455 |
| 倒排 | 409 | 409 |
| 相似 | 16,050 | 16,050 |
| TopK | 20,815 | 20,815 |

### 7.2 Hive 数仓（3.1.3）

已建 7 张表，全部 ORC 存储：

| 表 | 行数 | 说明 |
|---|---|---|
| `dwd_games` | 3,758 | 明细宽表（外部表指向 HDFS） |
| `dwd_game_tag` | 72,072 | 标签打平 |
| `dws_tag_stat` | 426 | 标签频次 + df_ratio |
| `dws_genre_stat` | 22 | 类型分布 |
| `dws_coop_stat` | 2 | 联机能力 |
| `dws_top_cluster` | 6 | 标签规模分档 |
| `dws_tag_stat_raw` | 426 | 中间表 |

```bash
# 查询示例（必须带 local.auto=false，否则 MapRedTask code 2）
hive --database playmate --hiveconf hive.exec.mode.local.auto=false \
  -e "SELECT tag, df FROM dws_tag_stat ORDER BY df DESC LIMIT 10;"
```

Hive 算出的标签数 **426**，与 MR3a 完全一致。

### 7.3 HBase（2.4.18）

```bash
start-hbase.sh          # 或 hbase-daemon.sh start master
hbase shell
```

| 表 | 行数 | RowKey 设计 |
|---|---|---|
| `games` | 3,758 | `appid`；列族 info/tag/rel |
| `game_tag` | 72,072 | `tag|appid` 倒排 |

三种查法均已验证：`get`（点查）、`scan` 前缀（倒排）、`SingleColumnValueFilter`（过滤）。

### 7.4 内存实况

WSL 7.6 GB 下同时跑 Hadoop(5 JVM) + Hive + HBase(3 JVM) 共 8 个 Java 进程，
实测可用，但余量不多。若卡顿，调整 `C:\Users\32137\.wslconfig` 的 `memory=10GB` 后
`wsl --shutdown` 重进。

### 7.5 完整验证脚本

```bash
bash /mnt/c/Users/32137/Desktop/产品开发实践/playmate-graph/hadoop/wsl/99_verify.sh
```

---

## 八 · 一句话总结

```bash
# 每次演示只需三条
wsl -d Ubuntu-24.04
cd ~/playmate/backend && ~/pmgvenv/bin/python app.py
# Windows 浏览器打开 http://localhost:8000
```

Hadoop 由 systemd 托管，开机自启，不需要每次手动 `start-all.sh`。
