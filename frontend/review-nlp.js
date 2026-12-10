'use strict';
(() => {
  const section=element('section');section.id='advanced-review';
  section.append(element('h2','方面情感与主题聚类 · 试验版'));
  const pilots=element('div');
  section.append(pilots);
  window.updateReviewShortcuts=games=>{
    pilots.replaceChildren();
    const ids=new Set(games.map(game=>String(game.appid)));
    for(const [id,name] of [['730','CS2'],['1091500','赛博朋克2077'],['413150','星露谷物语'],['252490','Rust'],['289070','文明VI']]){
      if(!ids.has(id))continue;
      const button=element('button',name);
      button.style.margin='4px';
      button.addEventListener('click',()=>{$('game').value=id;render();});
      pilots.append(button);
    }
    if(pilots.childElementCount)pilots.prepend(element('p','快捷查看'));
  };
  const status=element('p');status.setAttribute('role','status');section.append(status);
  const body=element('div');section.append(body);
  $('reason-section').before(section);
  let requestId=0;
  function sentimentComparison(axes) {
    const chart = element('div');
    chart.className = 'sentiment-comparison';
    chart.setAttribute('role', 'group');
    chart.setAttribute('aria-label', '六方面正负评价对比');
    for (const axis of axes) {
      const total = axis.positive + axis.negative;
      const enough = total >= 5;
      const detail = element('details');
      detail.className = 'sentiment-axis';
      const summary = element('summary');
      const heading = element('span');
      heading.className = 'sentiment-axis-heading';
      const sample = element('span', `${enough ? '' : '样本不足 · '}${total} 条明确评价`);
      sample.className = 'sentiment-axis-sample';
      heading.append(element('strong', axis.name), sample);

      const track = element('span');
      track.className = 'sentiment-track';
      track.setAttribute('aria-hidden', 'true');
      const values = element('span');
      values.className = 'sentiment-axis-values';
      for (const [kind, label] of [['positive', '正向'], ['negative', '负向']]) {
        const count = axis[kind];
        const value = element('span', `${label} ${count} 条${enough ? ' · ' + pct(count / total) : ''}`);
        value.className = 'sentiment-' + kind;
        values.append(value);
        if (enough) {
          const segment = element('span');
          segment.className = 'sentiment-track-' + kind;
          segment.style.width = 100 * count / total + '%';
          track.append(segment);
        }
      }
      const other = element('span', `混合 ${axis.mixed} 条 · 待判断 ${axis.uncertain} 条`);
      other.className = 'muted sentiment-axis-other';
      summary.append(heading, track, values, other);
      detail.append(summary);

      const evidence = element('div');
      evidence.className = 'sentiment-evidence';
      if (!axis.evidence.length) evidence.append(element('p', '当前样本没有可展示的原文片段。'));
      for (const example of axis.evidence) {
        evidence.append(element('p', `${example.polarity === 'positive' ? '正向' : '负向'} · 评论 ${example.recommendationid}`),
          element('blockquote', example.evidence));
      }
      detail.append(evidence);
      chart.append(detail);
    }
    return chart;
  }
  function display(data, game){
    body.replaceChildren();
    window.renderReviewOverview?.(game, data.absa.axes);
    body.append(element('p',`本次分析 ${data.audit.analyzed_reviews} 条去重非空评论。方面由词典定位，情感由中文评论模型判断；这是跨领域基线，尚未在游戏标注集上验证准确率。`));
    const method = element('p', '条形按每个方面的明确正负评价计算比例。混合和待判断另列。少于 5 条明确评价时只显示条数。展开任一方面可查看评论原文。');
    method.className = 'muted';
    body.append(element('h3', '六方面正负评价对比'), method, sentimentComparison(data.absa.axes));
    body.append(element('h3','好评与差评的独立主题建模'),element('p','下面的主题由 LDA 自动学习，标题是代表关键词，尚未经人工命名。好评中的主题不一定全是优点，差评中也可能包含赞扬。未归入主题的文本单独保留。'));
    const source = data.topics_source;
    const topicOrigin = source?.engine === 'spark'
      ? `主题来源：Spark 批处理（${source.games} 款游戏） · ${new Date(source.generated_at).toLocaleString('zh-CN')}`
      : '主题来源：原有单机分析快照';
    const topicSource = element('p', topicOrigin);
    topicSource.className = 'muted';
    body.append(topicSource);
    for(const group of data.topics){body.append(element('h3',group.label==='recommended'?'推荐评论中的主题':'不推荐评论中的主题'));if(group.state!=='complete'){body.append(element('p',group.message));continue;}body.append(element('p',`合格评论 ${group.eligible_reviews} 条；归入展示主题 ${group.assigned_reviews} 条；未归入 ${group.unassigned_reviews} 条。`));for(const topic of group.topics){const box=element('div');box.className='reason-item';box.append(element('strong',topic.title),element('p',`${topic.count} 条 · 占该标签合格样本 ${pct(topic.share)}`),element('p','关键词：'+topic.keywords.join('、')));const evidence=element('details');evidence.append(element('summary','查看代表评论'));for(const item of topic.examples)evidence.append(element('blockquote',item.text),element('small','评论编号 '+item.recommendationid));box.append(evidence);body.append(box);}}
    const provenance=element('details');provenance.append(element('summary','分析来源与局限'));for(const item of data.limitations)provenance.append(element('p',item));provenance.append(element('p','情感模型：'+data.model.name),element('p','情感分析生成时间：'+new Date(data.generated_at).toLocaleString('zh-CN')));body.append(provenance);
  }
  window.renderAdvancedReview=async game=>{
    const token=++requestId;
    const appid=String(game.appid);
    status.textContent=`正在加载 ${game.name} 的方面情感和主题分析…`;
    body.replaceChildren();
    try{
      const response=await fetch('/api/review-analysis/nlp/'+encodeURIComponent(appid));
      const payload=await response.json();
      if(token!==requestId)return;
      if(!response.ok){
        status.textContent=payload.detail||'增强分析暂不可用';
        return;
      }
      if(String(payload.data.appid)!==appid)throw new Error('分析结果与所选游戏不匹配');
      display(payload.data, game);
      status.textContent=`${game.name} · 方面情感和主题分析`;
    }catch{
      if(token===requestId){
        body.replaceChildren();
        status.textContent='增强分析暂不可用，基础分析仍可查看。';
      }
    }
  };
})();
