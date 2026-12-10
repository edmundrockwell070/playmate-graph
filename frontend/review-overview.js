'use strict';
(() => {
  const section = $('review-overview');
  const aspectNames = {
    visual: '画面表现', story: '剧情叙事', performance: '优化与稳定性',
    online: '联机体验', value: '付费与性价比', gameplay: '玩法与操作'
  };

  function joinPhrases(items, conjunction = '和') {
    return items.length < 2 ? (items[0] || '') : items.slice(0, -1).join('、') + conjunction + items.at(-1);
  }

  function leadingAxes(axes, polarity) {
    return axes.filter(axis => {
      const total = axis.positive + axis.negative;
      return total >= 5 && axis[polarity] * 5 >= total * 3;
    }).sort((a, b) => b[polarity] - a[polarity]).slice(0, 3);
  }

  function leadingReasons(items, polarity) {
    const grouped = new Map();
    for (const item of items) {
      if (item.polarity !== polarity) continue;
      const key = JSON.stringify([item.aspect, item.reason]);
      const previous = grouped.get(key);
      if (previous) {
        previous.count += item.count;
        previous.example ||= item.examples?.[0];
      } else {
        grouped.set(key, {reason: item.reason, count: item.count, example: item.examples?.[0]});
      }
    }
    return [...grouped.values()].filter(item => item.count >= 3)
      .sort((a, b) => b.count - a.count).slice(0, 3);
  }

  function summarize(game, positiveAspects, negativeAspects, strengths, issues) {
    if (!positiveAspects && !negativeAspects && !strengths && !issues) {
      return '当前评论样本里的明确反馈还不够多，暂时无法概括这款游戏的优缺点。';
    }
    const name = game.name && game.name !== game.appid ? `《${game.name}》` : '这款游戏';
    let positive = '';
    if (positiveAspects) {
      positive = `从这批评论看，${name}的${positiveAspects}比较受认可`;
      if (strengths) positive += `，玩家多次称赞${strengths}`;
    } else if (strengths) {
      positive = `${name}的评论中，玩家多次称赞${strengths}`;
    }

    let negative = '';
    if (negativeAspects) {
      negative = `${negativeAspects}的反馈偏负面`;
      if (issues) negative += `，评论中反复提到的问题有${issues}`;
    } else if (issues) {
      negative = `评论中反复提到的问题有${issues}`;
    }
    if (positive && negative) return `${positive}。不过，${negative}。`;
    if (positive) return `${positive}。当前样本里的明确负面反馈还不足以概括缺点。`;
    return `从${name}的这批评论看，${negative}。明确正向反馈还不足以概括优点。`;
  }

  function renderEvidence(feedback, hasAspects) {
    const target = $('review-overview-examples');
    target.replaceChildren();
    if (hasAspects) {
      const link = element('a', '查看六方面情感统计');
      link.href = '#advanced-review';
      const line = element('p');
      line.append(link);
      target.append(line);
    }
    for (const item of feedback) {
      const details = element('details');
      details.append(element('summary', `${item.reason}（${item.count} 条评论提及）`));
      if (item.example) {
        details.append(element('blockquote', item.example.evidence),
          element('small', '评论编号 ' + item.example.recommendationid));
      }
      target.append(details);
    }
  }

  window.renderReviewOverview = (game, axes = []) => {
    section.hidden = !game;
    if (!game) return;
    const items = game.reasons?.items || [];
    const strengths = leadingReasons(items, 'positive');
    const issues = leadingReasons(items, 'negative');
    const names = axis => aspectNames[axis.aspect] || axis.name;
    const positiveAspects = joinPhrases(leadingAxes(axes, 'positive').map(names));
    const negativeAspects = joinPhrases(leadingAxes(axes, 'negative').map(names));
    $('review-overview-text').textContent = summarize(game, positiveAspects, negativeAspects,
      joinPhrases(strengths.map(item => item.reason), '以及'), joinPhrases(issues.map(item => item.reason), '以及'));
    renderEvidence([...strengths, ...issues], Boolean(positiveAspects || negativeAspects));
  };
})();
