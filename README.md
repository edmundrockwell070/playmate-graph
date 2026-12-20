# 玩伴图谱 · PlayMate Graph

玩伴图谱是「大数据软件开发实践」课程项目。项目以 Steam 中文评论分析为重点，用 Spark 批量处理固定评论样本，展示玩法、优化等方面的反馈和原文依据。游戏知识图谱另支持找游戏、找搭子和为多人选联机游戏。

本目录是项目源码和离线产物的统一入口。Windows 直接读取这里的数据，WSL 完整模式启动时会从这里同步代码和展示所需的产物。移植所需的 WSL 安装镜像和离线依赖另放在同级安装目录。

## 可以演示什么

| 功能 | 页面行为和计算依据 |
| --- | --- |
| 中文评价分析 | Spark 批量清洗简繁中文评论，按游戏、评价方面和 Steam 推荐标签汇总。页面也展示原文证据、方面情感和 LDA 主题，可为其他游戏按需采集最多 300 条近期中文评论。 |
| 找游戏 | 按名称、类型、USD 预算、免费或付费、是否联机筛选。结果支持排序、分页及全量匹配统计。目录价格为采集时的快照。 |
| 相似游戏与标签推荐 | 选一款游戏或输入偏好标签。相似推荐融合 IDF 加权 Jaccard 和 MapReduce 预计算邻居，展示共享标签与推荐理由。 |
| 按玩家历史推荐 | 输入 SteamID64 或个人主页链接，排除已拥有游戏，按标签偏好（52%）、图谱相似度（28%）和采集时的评论热度（20%）排序。评论数按对数计分，5 万条封顶。另可查看合成玩家的 Spark ALS 与 PageRank 演示。 |
| 找搭子和一起玩什么 | 按口味、共同联机游戏和活跃度找搭子；也可选 2–4 人，从整个目录推荐符合队伍口味的联机游戏，并查看各成员已拥有的游戏。 |
| 图谱社区 | 浏览游戏相似关系和 GraphFrames 标签传播发现的社区。可以旋转、缩放图谱并查看游戏详情。 |
| Steam 在线人数榜 | 定时从 Steam 获取在线人数，Spark Structured Streaming 按最新一轮人数排行，并展示最近 12 轮内的采样趋势。 |
| 社区帖子与个性化推荐 | 登录用户可发布游戏帖子、关联游戏和兴趣标签，浏览推荐/最新/热门信息流，点赞、评论和举报。推荐综合账号偏好标签、已拥有或想玩的游戏标签、互动热度、管理员人工推流权重与发布时间。帖子作者可直接发起好友申请。管理员可通过受保护的后端接口处理举报、隐藏/恢复帖子和设置推流期限。 |
| 好友与私信 | 按站内用户 ID、用户名、昵称或 SteamID64 搜索玩家，或从社区帖子作者处申请添加好友；对方通过后双方可私信，聊天记录只对好友开放，并通过短间隔轮询更新。聊天消息可通过下拉原因表单举报，管理员可审核后给予警告、限时封禁或解封。 |
| 商店详情 | 查看 Steam 玩家评论，或打开游戏的 Steam 商店页。 |

Steam 游戏、评论、目录价格和榜单在线人数来自实际采集。组队演示使用合成玩家画像和游玩交互。

论坛管理员通过服务端环境变量 `PLAYMATE_ADMIN_USERNAMES` 配置，填写一个或多个已注册用户名，以逗号分隔。也可写入项目根目录或其上一级目录的 `.env`。访问 `/admin` 可打开可视化管理台，登录后可查看帖子和聊天举报、发布/隐藏/移除/恢复帖子、设置或取消人工推流、发布玩家端版本、警告用户、限时封禁和解封。聊天举报处理会记录管理员、处理时间、警告次数或封禁到期时间。API 文档仍可通过 `/docs` 查看。对应接口包括：`GET /api/admin/community/posts` 管理帖子，`PUT /api/admin/community/posts/{id}/status` 发布、隐藏或移除帖子，`PUT /api/admin/community/posts/{id}/feature` 设置人工推流及有效小时数，`GET /api/admin/community/reports` 查看帖子举报，`POST /api/admin/community/reports/{id}/resolve` 处理帖子举报，`POST /api/social/messages/{id}/report` 提交聊天消息举报，`GET /api/admin/social/reports` 和 `POST /api/admin/social/reports/{id}/resolve` 审核聊天举报，`GET /api/admin/social/users` 查看处罚账号，`POST /api/admin/social/users/{id}/unban` 解封账号。

## 应用版入口

项目现在提供**玩家端手机应用**和**电脑管理员网页**两个使用端：

- **玩家手机端**：打开部署服务器的 `/`，使用社区推荐、帖子发布、举报、好友申请、私信、游戏推荐和组队等功能。手机浏览器支持时，页面顶部会出现“安装玩家端”按钮，也可以使用浏览器菜单中的“安装应用”或“添加到主屏幕”。仓库的 `mobile/` 目录提供 Android Capacitor 工程，可编译真正的 Android APK。
- **管理员电脑端**：打开部署服务器的 `/admin`，继续使用电脑浏览器登录管理台，处理举报、帖子状态和人工推流。管理员端不打包进手机 App。

当前演示或正式部署时，只需将手机端/浏览器指向实际部署的服务器地址（例如 `https://你的服务器域名/` 或 `http://你的服务器IP`）：

- 玩家网页和 APK 后端地址：`http(s)://<服务器地址>/`
- 管理员管理台：`http(s)://<服务器地址>/admin`
- 健康检查：`http(s)://<服务器地址>/api/health`

需要构建连接指定后端地址的 APK 时，在仓库根目录执行 `.\mobile\build-player-apk.ps1 -ServerUrl "https://你的服务器域名" -BuildType debug`，构建说明见 [`mobile/README.md`](mobile/README.md) 和 [`mobile/PRODUCTION.md`](mobile/PRODUCTION.md)。若暂时使用 HTTP 地址，公开正式发布前应切换到 HTTPS 域名，并为后端配置持久化数据库和随机 JWT 密钥。

管理员可在 `/admin` 的“应用版本”页发布版本号和更新说明。玩家端启动时会检查 `GET /api/app/version`，检测到新版本后显示“立即更新”按钮；当前 APK 通过服务器加载网页资源，因此网页、社区和聊天功能更新后用户刷新即可获得新版本，不需要重新安装 APK。若修改了 Android 原生代码或需要发布新的 APK 文件，仍需构建并提供新的 APK 地址，版本页可填写可选的 APK 下载地址。

### 视觉主题与移动端导航

用户端、管理员端、评价分析页和 Android 启动画面采用统一的深黑 + 暖米棕视觉风格；移动端（`<=650px`）提供左上角抽屉菜单（集中功能入口、账号卡片、版本记录与退出登录）、底部 5 项快捷导航栏以及 Android 返回键优先收起抽屉/回退历史视图。

玩家端顶部的“版本记录”按钮通过 `GET /api/app/releases` 展示历史版本、发布时间、更新说明和 APK 下载地址。管理员发布新版本后，玩家端可以直接刷新网页资源获取更新；原生 Android 代码变化仍需发布新的 APK。

玩家端 PWA 使用玩家清单、图标和 Service Worker；离线缓存只包含页面、脚本和图标，不缓存 API 返回值、登录令牌、帖子、举报或私信。若要让普通用户只下载 App 即可使用，必须先把后端部署到公网 HTTPS 地址，并使用持久化存储，不能依赖开发者电脑或局域网。Android 原生包装和公网构建步骤见 [`mobile/README.md`](mobile/README.md) 与 [`mobile/PRODUCTION.md`](mobile/PRODUCTION.md)。

管理员身份由 `PLAYMATE_ADMIN_USERNAMES=admin` 授权，账号本身需先在站点注册。当前服务器的管理员账号由项目负责人提供，密码不写入仓库；请通过安全渠道获取或在部署环境中重置。干净克隆的数据库不会自动包含该账号，公开部署时请使用强密码并妥善配置服务端环境变量。

好友与私信接口要求登录：`GET /api/social/users?q=...` 按站内用户 ID、用户名、昵称或 SteamID64 查找，`POST /api/social/friend-requests` 发起好友申请，`GET /api/social/summary` 查看好友和待处理申请，`PUT /api/social/friend-requests/{user_id}` 通过或拒绝申请；只有申请通过后，双方才可使用 `/api/social/friends/{user_id}/messages` 读取和发送消息。好友与消息表会在服务启动时自动创建。

## 数据与实验结果

- **中文评论**于 2026 年 11 月 22 日验收固定样本。500 款游戏各 2,000 条简繁中文评论，共 1,000,000 条。Spark 批处理复用已有清洗与方面规则，输出 Parquet 明细和网页统计快照。已有情感模型与 LDA 结果使用 816,524 条清洗后的评论，包含 150,214 个候选证据片段。结果覆盖玩法操作、剧情叙事、画面美术、优化稳定性、服务器联机、付费性价比六个方面。见 [Spark 评论批处理](docs/Spark评论批处理.md)。
- **LDA 主题**在 Spark `local[4]` 全量复现后接入网页。500 款游戏的 1,000 个主题分组与原有输出严格一致，网页仍从原有快照读取方面情感。见 [全量耗时与一致性](docs/实验与评估报告.md#81-steam-中文评论-lda-全量耗时与一致性)。
- **游戏图谱**有 3,758 款游戏、426 个标签、9,334 个节点和 165,650 条边。MapReduce 另外生成 20,815 条 Top-K 游戏相似边，供网站查询。
- **推荐实验**中，内容与图谱融合的 NDCG@10 为 0.1668，相比纯内容的 0.1602 有提升。同一份报告中的本地 NumPy ALS 记录为 0.1814。网站使用的 Spark ALS 产物来自另一份实验输入和划分，对应 NDCG@10 为 0.0244。两次 ALS 指标应分别解读。
- **评估边界**是，推荐实验使用合成玩家数据，中文评论样本不能代表全历史评价，方面情感模型尚无独立、人工标注的真实游戏评论集验证准确率。

原始口径和产物见 [Steam 数据集](docs/Steam数据集说明.md)、[实验与评估报告](docs/实验与评估报告.md)、[Spark ALS 指标](data/out/als_spark_prod.tsv.metrics.txt)、[500 款样本清单](docs/review-counts/2026-11-22/selection-500-2000.json)和 [NLP 验收](docs/review-counts/2026-11-22/nlp-verification.json)。

## 启动与验证

真实账号推荐需要服务端配置 `STEAM_API_KEY`，可通过环境变量或项目根目录的本地 `.env` 提供。Windows 启动脚本也可读取项目上一级工作目录的 `.env`。访问者只需填写账号并公开个人资料和游戏详情。支持 `steamcommunity.com/profiles/数字ID` 和 `steamcommunity.com/id/自定义名` 两种个人主页。时长不可用时，按目录中匹配到的已拥有游戏计算偏好。

### Windows 本地预览

在本目录打开 PowerShell。已有 `.venv-local` 或 `.venv` 的同学可以直接运行最后一行。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install fastapi "uvicorn[standard]" httpx
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\start-local.ps1
```

打开 [首页](http://127.0.0.1:8010/)和 [中文评价分析](http://127.0.0.1:8010/static/review-analysis.html)。使用 API 可访问 [Swagger 文档](http://127.0.0.1:8010/docs)。本地模式直接读取 `data/out/`，无需启动 Hadoop 或重跑 Spark。端口占用时可以向脚本传入 `-Port 8012`。

按 `Ctrl+C` 或关闭启动网站的终端即可停止本地服务；再次运行启动脚本就能重新打开。关闭浏览器标签页只会关闭页面。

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

Steam 在线人数榜需另开终端运行采集任务。默认每 5 分钟查询目录中历史在线人数靠前的 30 款游戏，实际排名和趋势只用 Steam 当轮返回的数据。第一次成功采集就能排名，至少两次才有趋势。Windows 本地预览（8010）与 WSL 完整模式（8011）读取同一份 Spark 结果。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\start-trending.ps1
```

可用 `-AppIds '730,570,440'` 指定监测范围、`-IntervalSeconds 120` 调整轮询间隔（最短 60 秒）、`-Batches 2` 做短时测试。使用本机 HTTP 代理时可传 `-Proxy http://127.0.0.1:7890`。页面刷新只读取已生成的快照。失败的游戏不会被记作零在线；整轮失败或快照过期时，页面会标明。在线人数只覆盖连接到 Steam 的玩家。 [Steamworks 接口说明](https://partner.steamgames.com/doc/webapi/ISteamUserStats#GetNumberOfCurrentPlayers)

若只采到部分游戏，Spark 保留同一监测范围上次的完整榜单，同时显示本轮覆盖量和榜单采集时间。监测范围还没有完整榜单时，才展示最新可用的部分结果。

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
| `spark/` | 中文评论批处理、ALS、GraphFrames、流式热度榜及评估脚本 |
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
