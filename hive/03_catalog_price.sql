-- Independent table over the exact 25-column MR1 output. No existing tables dropped.
-- beeline --hivevar clean_path=/playmate/clean -f hive/03_catalog_price.sql
USE playmate;
CREATE EXTERNAL TABLE IF NOT EXISTS catalog_clean_snapshot (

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
ROW FORMAT DELIMITED FIELDS TERMINATED BY '\t'
STORED AS TEXTFILE LOCATION '${hivevar:clean_path}';
ALTER TABLE catalog_clean_snapshot SET LOCATION '${hivevar:clean_path}';

CREATE OR REPLACE VIEW catalog_price_normalized AS
SELECT appid, name, genres, coop, multiplayer,
       CASE WHEN is_free=1 THEN 0.0
            WHEN price_usd >= 0 AND price_usd <= 1.7976931348623157E308 THEN price_usd
            ELSE NULL END AS effective_price
FROM catalog_clean_snapshot;

CREATE TABLE IF NOT EXISTS ads_catalog_genre_price (
  genre STRING, price_band STRING, game_count BIGINT,
  known_prices BIGINT, average_price DOUBLE, coop_games BIGINT
) STORED AS ORC;

INSERT OVERWRITE TABLE ads_catalog_genre_price
SELECT genre, price_band, COUNT(*), COUNT(effective_price),
       ROUND(AVG(effective_price),2), SUM(CASE WHEN coop=1 OR multiplayer=1 THEN 1 ELSE 0 END)
FROM (
  SELECT DISTINCT appid, TRIM(genre) AS genre, effective_price, coop, multiplayer,
    CASE WHEN effective_price IS NULL THEN '价格未知'
         WHEN effective_price=0 THEN '免费'
         WHEN effective_price<=10 THEN '0–10 USD（不含 0）'
         WHEN effective_price<=30 THEN '10–30 USD'
         WHEN effective_price<=60 THEN '30–60 USD'
         ELSE '60 USD 以上' END AS price_band
  FROM catalog_price_normalized
  LATERAL VIEW explode(split(genres, '\\|')) g AS genre
  WHERE TRIM(genre) <> ''
) expanded
GROUP BY genre, price_band;

SELECT * FROM ads_catalog_genre_price ORDER BY genre, price_band;
-- Multi-genre games appear in multiple genre groups; do not sum across genres for catalog total.
