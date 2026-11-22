USE playmate;
SELECT metric, value FROM ads_kg_overview WHERE dt='2026-11-07' ORDER BY metric;
SELECT 'ods_games_clean', COUNT(*) FROM ods_games_clean WHERE dt='2026-11-07';
SELECT 'dwd_game_tag', COUNT(*) FROM dwd_game_tag WHERE dt='2026-11-07';
SELECT 'dwd_tag_rules', COUNT(*) FROM dwd_tag_rules WHERE dt='2026-11-07';
SELECT 'dwd_game_similarity', COUNT(*) FROM dwd_game_similarity WHERE dt='2026-11-07';
SELECT 'dws_tag_stat', COUNT(*) FROM dws_tag_stat WHERE dt='2026-11-07';
SELECT 'dws_coop_pool', COUNT(*) FROM dws_coop_pool WHERE dt='2026-11-07';
