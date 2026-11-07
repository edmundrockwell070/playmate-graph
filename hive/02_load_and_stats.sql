-- ============================================================================
--  PlayMate Graph —— Hive 数仓装载与多维分析 SQL
--  依赖：01_create_tables.sql 已建表；MapReduce 作业已产出到 HDFS
--
--  分区约定：dt = 数据日期，例如 2026-10-26
--  执行：beeline -u jdbc:hive2://localhost:10000 \
--            --hivevar dt=2026-10-26 -f 02_load_and_stats.sql
-- ============================================================================

USE playmate;

-- ---------------------------------------------------------------------------
-- 0. 把 MR 产出挂到分区上（Hive 外部表只登记元数据，不搬数据）
-- ---------------------------------------------------------------------------
ALTER TABLE ods_games_clean   ADD IF NOT EXISTS PARTITION (dt='${hivevar:dt}')
  LOCATION '/playmate/clean';
ALTER TABLE dwd_game_similarity ADD IF NOT EXISTS PARTITION (dt='${hivevar:dt}')
  LOCATION '/playmate/topk';
ALTER TABLE dwd_tag_rules      ADD IF NOT EXISTS PARTITION (dt='${hivevar:dt}')
  LOCATION '/playmate/rules';

-- 新增分区后让 Hive 感知 HDFS 上的新文件
MSCK REPAIR TABLE ods_games_clean;

-- ---------------------------------------------------------------------------
-- 1. DWD：把 tags 字段炸平成 游戏-标签 明细
--    lateral view explode 是 Hive 处理多值字段的标准手法，
--    比在应用层 split 更适合"任意维度下钻"的分析场景。
-- ---------------------------------------------------------------------------
INSERT OVERWRITE TABLE dwd_game_tag PARTITION (dt='${hivevar:dt}')
SELECT appid, name, tag
FROM ods_games_clean
LATERAL VIEW explode(split(tags, '\\|')) t AS tag
WHERE dt = '${hivevar:dt}' AND tag <> '';

-- ---------------------------------------------------------------------------
-- 2. DWS：标签统计宽表
--    这里计算 df_ratio —— 它直接决定了 MR4 里 IDF 过滤的阈值该怎么定。
--    df_ratio > 0.2 的标签就是"通用标签"，参与相似度会造成同质化。
-- ---------------------------------------------------------------------------
INSERT OVERWRITE TABLE dws_tag_stat PARTITION (dt='${hivevar:dt}')
SELECT
    g.tag,
    COUNT(DISTINCT g.appid)                                   AS game_count,
    ROUND(COUNT(DISTINCT g.appid) / MAX(t.total_games), 4)    AS df_ratio,
    ROUND(AVG(c.positive_rate), 4)                            AS avg_rate,
    ROUND(AVG(c.price_usd), 2)                                AS avg_price,
    ROUND(AVG(c.coop), 4)                                     AS coop_ratio
FROM dwd_game_tag g
JOIN ods_games_clean c
  ON g.appid = c.appid AND c.dt = '${hivevar:dt}'
CROSS JOIN (
    SELECT COUNT(*) AS total_games FROM ods_games_clean WHERE dt = '${hivevar:dt}'
) t
WHERE g.dt = '${hivevar:dt}'
GROUP BY g.tag;

-- ---------------------------------------------------------------------------
-- 3. DWS：可组队游戏池
--    组队推荐的前提是"两人有共同的、能一起玩的游戏"，
--    所以必须先把单机游戏剔除，否则推荐的搭子根本没有可玩的交集。
-- ---------------------------------------------------------------------------
INSERT OVERWRITE TABLE dws_coop_pool PARTITION (dt='${hivevar:dt}')
SELECT
    appid,
    name,
    coop,
    multiplayer,
    owners_high,
    CONCAT_WS('|', COLLECT_SET(tag))
FROM ods_games_clean
LATERAL VIEW explode(split(tags, '\\|')) t AS tag
WHERE dt = '${hivevar:dt}'
  AND (coop = 1 OR multiplayer = 1)
GROUP BY appid, name, coop, multiplayer, owners_high;

-- ---------------------------------------------------------------------------
-- 4. ADS：图谱概览指标（前端首页看板）
-- ---------------------------------------------------------------------------
INSERT OVERWRITE TABLE ads_kg_overview PARTITION (dt='${hivevar:dt}')
SELECT '游戏节点数', COUNT(*), 'ods_games_clean 去重后'
FROM ods_games_clean WHERE dt = '${hivevar:dt}'
UNION ALL
SELECT '标签节点数', COUNT(DISTINCT tag), 'dwd_game_tag 去重后'
FROM dwd_game_tag WHERE dt = '${hivevar:dt}'
UNION ALL
SELECT '游戏-标签边数', COUNT(*), 'has_tag 关系'
FROM dwd_game_tag WHERE dt = '${hivevar:dt}'
UNION ALL
SELECT '相似度边数', COUNT(*), 'similar_to 关系（Top-15 截断后）'
FROM dwd_game_similarity WHERE dt = '${hivevar:dt}'
UNION ALL
SELECT '关联规则数', COUNT(*), 'tag 共现规则（置信度>=0.1 且 lift>1）'
FROM dwd_tag_rules WHERE dt = '${hivevar:dt}'
UNION ALL
SELECT '可联机游戏数', COUNT(*), 'coop=1 或 multiplayer=1'
FROM ods_games_clean WHERE dt = '${hivevar:dt}' AND (coop = 1 OR multiplayer = 1);

-- ---------------------------------------------------------------------------
-- 5. 分析查询（报告里可以直接出图）
-- ---------------------------------------------------------------------------

-- 5.1 品类分布 Top 20（回答"这个数据集偏向什么类型的游戏"）
-- SELECT tag, game_count, df_ratio
-- FROM dws_tag_stat WHERE dt='${hivevar:dt}'
-- ORDER BY game_count DESC LIMIT 20;

-- 5.2 最"通用"的标签 —— 论证为什么要做 IDF 过滤
-- SELECT tag, game_count, df_ratio
-- FROM dws_tag_stat WHERE dt='${hivevar:dt}'
-- ORDER BY df_ratio DESC LIMIT 15;

-- 5.3 区分度最高的小众标签（df_ratio 低但样本足够）
-- SELECT tag, game_count, df_ratio, avg_rate
-- FROM dws_tag_stat WHERE dt='${hivevar:dt}' AND game_count BETWEEN 30 AND 200
-- ORDER BY avg_rate DESC LIMIT 20;

-- 5.4 各年份游戏数量与平均好评率（观察市场趋势）
-- SELECT release_year,
--        COUNT(*) AS games,
--        ROUND(AVG(positive_rate), 4) AS avg_rate,
--        ROUND(AVG(price_usd), 2) AS avg_price
-- FROM ods_games_clean WHERE dt='${hivevar:dt}' AND release_year <> ''
-- GROUP BY release_year ORDER BY release_year;

-- 5.5 最强的标签关联规则（置信度高 + 支持度够）
-- SELECT tag_a, tag_b, cooc, support, conf_a2b, lift
-- FROM dwd_tag_rules WHERE dt='${hivevar:dt}' AND support > 0.02
-- ORDER BY conf_a2b DESC LIMIT 20;

-- 5.6 相似度最高的游戏对（人工检查推荐质量）
-- SELECT s.appid_a, a.name, s.appid_b, b.name, s.common, s.jaccard
-- FROM dwd_game_similarity s
-- JOIN ods_games_clean a ON s.appid_a = a.appid AND a.dt='${hivevar:dt}'
-- JOIN ods_games_clean b ON s.appid_b = b.appid AND b.dt='${hivevar:dt}'
-- WHERE s.dt='${hivevar:dt}'
-- ORDER BY s.jaccard DESC LIMIT 20;

-- 5.7 联机游戏占比（组队功能的可行性论证）
-- SELECT
--   SUM(CASE WHEN coop=1 OR multiplayer=1 THEN 1 ELSE 0 END) AS coop_games,
--   COUNT(*) AS total,
--   ROUND(SUM(CASE WHEN coop=1 OR multiplayer=1 THEN 1 ELSE 0 END)/COUNT(*), 4) AS ratio
-- FROM ods_games_clean WHERE dt='${hivevar:dt}';
