-- ============================================================================
--  PlayMate Graph —— Hive 数据仓库分层建表脚本
--  分层：ODS（原始） → DWD（明细） → DWS（主题宽表） → ADS（应用结果）
--
--  设计说明：
--    全部使用 EXTERNAL TABLE + LOCATION，指向 HDFS 上 MapReduce 的产出目录。
--    这样 MR 作业重跑覆盖数据时，Hive 表不需要重建 —— 数仓与计算解耦。
--    分区：按 dt 做日期分区，支持按天增量重跑。
--
--  执行：
--    beeline -u jdbc:hive2://localhost:10000 -f 01_create_ods.sql
-- ============================================================================

CREATE DATABASE IF NOT EXISTS playmate
  COMMENT '玩伴图谱：Steam 游戏知识图谱与组队推荐'
  LOCATION '/user/hive/warehouse/playmate.db';

USE playmate;

-- ---------------------------------------------------------------------------
-- ODS 层：原始数据，不加任何业务约束，保持"原样落地"
-- ---------------------------------------------------------------------------

-- ODS-1 原始游戏 JSON（一行一条，由采集脚本产出）
DROP TABLE IF EXISTS ods_games_raw;
CREATE EXTERNAL TABLE ods_games_raw (
  raw_line STRING
)
COMMENT 'Steam 原始采集数据，一行一条 JSON，未做任何清洗'
PARTITIONED BY (dt STRING)
ROW FORMAT DELIMITED FIELDS TERMINATED BY '\u0001'
STORED AS TEXTFILE
LOCATION '/playmate/ods/games_raw';

-- ODS-2 清洗后的游戏维表（MR1 产出）
DROP TABLE IF EXISTS ods_games_clean;
CREATE EXTERNAL TABLE ods_games_clean (
  appid           STRING   COMMENT 'Steam AppID，游戏唯一标识',
  name            STRING   COMMENT '游戏名称',
  developers      STRING   COMMENT '开发商，多值用 | 分隔',
  publishers      STRING   COMMENT '发行商，多值用 | 分隔',
  genres          STRING   COMMENT '官方类型，多值用 | 分隔',
  categories      STRING   COMMENT '功能分类（含 Co-op/Multi-player 等），多值用 | 分隔',
  tags            STRING   COMMENT '社区标签，多值用 | 分隔',
  release_year    STRING   COMMENT '发行年份',
  price_usd       DOUBLE   COMMENT '美元价格',
  is_free         INT      COMMENT '是否免费 0/1',
  metacritic      INT      COMMENT 'Metacritic 评分',
  owners_low      BIGINT   COMMENT '持有量区间下界',
  owners_high     BIGINT   COMMENT '持有量区间上界',
  positive        BIGINT   COMMENT '好评数',
  negative        BIGINT   COMMENT '差评数',
  review_total    BIGINT   COMMENT '总评价数',
  positive_rate   DOUBLE   COMMENT '好评率 0~1',
  ccu             BIGINT   COMMENT '当前在线人数峰值',
  avg_forever     BIGINT   COMMENT '平均累计游玩时长（分钟）',
  dlc_count       INT      COMMENT 'DLC 数量',
  plat_win        INT      COMMENT '支持 Windows',
  plat_mac        INT      COMMENT '支持 macOS',
  plat_linux      INT      COMMENT '支持 Linux',
  coop            INT      COMMENT '支持合作游玩 0/1',
  multiplayer     INT      COMMENT '支持多人对战 0/1'
)
COMMENT '清洗后的游戏维表，MR1 按 appid 去重产出'
PARTITIONED BY (dt STRING)
ROW FORMAT DELIMITED FIELDS TERMINATED BY '\t'
STORED AS TEXTFILE
LOCATION '/playmate/ods/games_clean';

-- ---------------------------------------------------------------------------
-- DWD 层：明细事实表，粒度到"实体-关系"，即图谱三元组
-- ---------------------------------------------------------------------------

-- DWD-1 图谱三元组统一表（节点与边都放这里，便于统一入 HBase）
DROP TABLE IF EXISTS dwd_kg_triple;
CREATE EXTERNAL TABLE dwd_kg_triple (
  subject   STRING  COMMENT '主语实体 ID，如 game:730',
  predicate STRING  COMMENT '关系类型，如 has_tag / similar_to / developed_by',
  object    STRING  COMMENT '宾语实体 ID，如 tag:Action',
  weight    DOUBLE  COMMENT '边权重：共现次数、Jaccard、置信度等'
)
COMMENT '知识图谱三元组明细，节点关系统一存储'
PARTITIONED BY (dt STRING)
ROW FORMAT DELIMITED FIELDS TERMINATED BY '\t'
STORED AS ORC
LOCATION '/playmate/dwd/kg_triple';

-- DWD-2 游戏-标签明细（用于标签维度下钻，等价于把 tags 字段炸开）
DROP TABLE IF EXISTS dwd_game_tag;
CREATE EXTERNAL TABLE dwd_game_tag (
  appid STRING,
  name  STRING,
  tag   STRING
)
COMMENT '游戏-标签明细（一路拆平），支持任意标签维度聚合'
PARTITIONED BY (dt STRING)
STORED AS ORC
LOCATION '/playmate/dwd/game_tag';

-- DWD-3 标签共现 / 关联规则明细（MR2 产出）
DROP TABLE IF EXISTS dwd_tag_rules;
CREATE EXTERNAL TABLE dwd_tag_rules (
  tag_a       STRING,
  tag_b       STRING,
  cooc        BIGINT COMMENT '共现游戏数',
  support     DOUBLE COMMENT '支持度',
  conf_a2b    DOUBLE COMMENT '置信度 A→B',
  conf_b2a    DOUBLE COMMENT '置信度 B→A',
  lift        DOUBLE COMMENT '提升度，>1 为正相关'
)
COMMENT '标签关联规则，用于解释"为什么这两个标签常一起出现"'
PARTITIONED BY (dt STRING)
ROW FORMAT DELIMITED FIELDS TERMINATED BY '\t'
STORED AS TEXTFILE
LOCATION '/playmate/dwd/tag_rules';

-- DWD-4 游戏相似度边（MR4 产出）
DROP TABLE IF EXISTS dwd_game_similarity;
CREATE EXTERNAL TABLE dwd_game_similarity (
  appid_a    STRING,
  appid_b    STRING,
  common     INT    COMMENT '共同标签数（IDF 过滤后）',
  jaccard    DOUBLE COMMENT 'Jaccard 相似度'
)
COMMENT '游戏相似度边，每游戏 Top-K（默认 K=15）'
PARTITIONED BY (dt STRING)
ROW FORMAT DELIMITED FIELDS TERMINATED BY '\t'
STORED AS TEXTFILE
LOCATION '/playmate/dwd/game_similarity';

-- DWD-5 用户-游戏交互（真实 Steam API + 合成用户，需在字段中区分来源）
DROP TABLE IF EXISTS dwd_user_game;
CREATE EXTERNAL TABLE dwd_user_game (
  user_id     STRING,
  appid       STRING,
  playtime    BIGINT COMMENT '累计游玩分钟数',
  source      STRING COMMENT 'real=Steam API 实测, synthetic=按标签分布合成'
)
COMMENT '用户-物品交互矩阵，供 ALS 协同过滤训练'
PARTITIONED BY (dt STRING)
ROW FORMAT DELIMITED FIELDS TERMINATED BY '\t'
STORED AS ORC
LOCATION '/playmate/dwd/user_game';

-- ---------------------------------------------------------------------------
-- DWS 层：主题宽表，按分析主题预聚合
-- ---------------------------------------------------------------------------

-- DWS-1 游戏画像宽表（一行一款游戏，把所有属性拼好，供在线查询）
DROP TABLE IF EXISTS dws_game_profile;
CREATE EXTERNAL TABLE dws_game_profile (
  appid          STRING,
  name           STRING,
  release_year   STRING,
  price_usd      DOUBLE,
  is_free        INT,
  positive_rate  DOUBLE,
  review_total   BIGINT,
  owners_high    BIGINT,
  avg_forever    BIGINT,
  tag_count      INT,
  top_tags       STRING COMMENT '按 IDT 权重排序的前 5 个标签，逗号分隔',
  developer      STRING COMMENT '主开发商',
  publisher      STRING COMMENT '主发行商',
  coop           INT,
  multiplayer    INT,
  neighbor_count INT COMMENT 'Top-K 邻居数'
)
COMMENT '游戏画像宽表，在线推荐直接查这张表'
PARTITIONED BY (dt STRING)
STORED AS ORC
LOCATION '/playmate/dws/game_profile';

-- DWS-2 标签统计宽表（标签热度、区分度）
DROP TABLE IF EXISTS dws_tag_stat;
CREATE EXTERNAL TABLE dws_tag_stat (
  tag         STRING,
  game_count  BIGINT COMMENT '文档频次 df',
  df_ratio    DOUBLE COMMENT 'df / 总游戏数，越大越通用',
  avg_rate    DOUBLE COMMENT '带该标签游戏的平均好评率',
  avg_price   DOUBLE COMMENT '带该标签游戏的平均价格',
  coop_ratio  DOUBLE COMMENT '带该标签游戏中支持合作的比例'
)
COMMENT '标签统计宽表。df_ratio 高的标签区分度低，应作为停用词'
PARTITIONED BY (dt STRING)
STORED AS ORC
LOCATION '/playmate/dws/tag_stat';

-- DWS-3 可组队游戏池（联机能力筛选后的候选集）
DROP TABLE IF EXISTS dws_coop_pool;
CREATE EXTERNAL TABLE dws_coop_pool (
  appid       STRING,
  name        STRING,
  coop        INT,
  multiplayer INT,
  owners_high BIGINT,
  top_tags    STRING
)
COMMENT '可联机游戏池。本数据集 1742/3758 ≈ 46% 支持联机，组队候选充足'
PARTITIONED BY (dt STRING)
STORED AS ORC
LOCATION '/playmate/dws/coop_pool';

-- ---------------------------------------------------------------------------
-- ADS 层：应用结果表，直接对接后端 API
-- ---------------------------------------------------------------------------

-- ADS-1 游戏相似推荐结果（离线算好，在线直接查）
DROP TABLE IF EXISTS ads_game_recall;
CREATE EXTERNAL TABLE ads_game_recall (
  appid      STRING,
  rank_no    INT    COMMENT '推荐位次，1 最优',
  rec_appid  STRING,
  score      DOUBLE COMMENT '融合分数',
  reason     STRING COMMENT '推荐理由，如 共享标签: Survival|Crafting'
)
COMMENT '游戏相似召回结果，离线批量算好，在线点查'
PARTITIONED BY (dt STRING)
STORED AS ORC
LOCATION '/playmate/ads/game_recall';

-- ADS-2 组队搭子推荐结果
DROP TABLE IF EXISTS ads_playmate_match;
CREATE EXTERNAL TABLE ads_playmate_match (
  user_id       STRING,
  rank_no       INT,
  mate_user_id  STRING,
  score         DOUBLE COMMENT '组队契合度',
  shared_games  INT    COMMENT '共同可联机游戏数',
  reason        STRING
)
COMMENT '玩家组队匹配结果，体现"人-人"推荐这一增量价值'
PARTITIONED BY (dt STRING)
STORED AS ORC
LOCATION '/playmate/ads/playmate_match';

-- ADS-3 图谱概览指标（给前端首页做数字看板）
DROP TABLE IF EXISTS ads_kg_overview;
CREATE EXTERNAL TABLE ads_kg_overview (
  metric STRING,
  value  BIGINT,
  detail STRING
)
COMMENT '图谱规模概览：节点数、边数、各关系类型占比'
PARTITIONED BY (dt STRING)
STORED AS ORC
LOCATION '/playmate/ads/kg_overview';

SHOW TABLES;
