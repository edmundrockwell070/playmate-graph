'use strict';
(() => {
  const format = new Intl.NumberFormat('zh-CN');
  const n = value => format.format(value);
  const section = $('spark-review');
  let requestId = 0;

  function cell(count, total) {
    return total ? `${n(count)} 条（${pct(count / total)}）` : '—';
  }

  window.renderSparkReview = async selectedGame => {
    const token = ++requestId;
    section.hidden = true;
    try {
      const response = await fetch('/api/review-analysis/batch/' + encodeURIComponent(selectedGame.appid));
      if (!response.ok || token !== requestId) return;
      const {data} = await response.json();
      if (token !== requestId) return;
      const {totals, game, aspects, run} = data;
      $('spark-review-scope').textContent =
        `本批采集样本覆盖 ${n(totals.games)} 款游戏，共 ${n(totals.input_rows)} 条。Spark 清洗去重后保留 ${n(totals.analyzed_reviews)} 条，并提取了 ${n(totals.candidate_clauses)} 个方面评价候选片段。`;
      $('spark-review-game').textContent =
        `${selectedGame.name}：${n(game.input_rows)} 条原始样本，${n(game.analyzed_reviews)} 条进入分析，其中 ${n(game.schinese)} 条简体、${n(game.tchinese)} 条繁体。共 ${n(game.reviews_with_candidates)} 条评论含有明确的方面评价线索。`;
      const body = $('spark-review-aspects');
      body.replaceChildren();
      for (const [aspect, label] of Object.entries(aspects)) {
        const counts = game.aspects[aspect];
        row(body, [label, cell(counts.recommended, game.recommended),
          cell(counts.not_recommended, game.not_recommended), cell(counts.unknown, game.unknown_recommendation)]);
      }
      $('spark-review-run').textContent =
        `Spark ${run.spark_version} · ${run.master} · ${run.input_partitions} 个输入分区 · 批处理及写入耗时 ${n(run.elapsed_seconds)} 秒`;
      section.hidden = false;
    } catch {
      if (token === requestId) section.hidden = true;
    }
  };
})();
