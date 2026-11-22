'use strict';
(() => {
  const section=element('section');section.id='advanced-review';
  section.append(element('h2','方面情感与主题聚类 · 试验版'));
  const pilots=element('div');pilots.append(element('p','已完成500款游戏分析，可在游戏列表中选择。快捷查看：'));
  for(const [id,name] of [['730','CS2'],['1091500','赛博朋克2077'],['413150','星露谷物语'],['252490','Rust'],['289070','文明VI']]){const button=element('button',name);button.style.margin='4px';button.addEventListener('click',async()=>{await load();if(report&&report.games.some(g=>g.appid===id)){$('game').value=id;render();}});pilots.append(button);}section.append(pilots);
  const status=element('p');status.setAttribute('role','status');section.append(status);
  const body=element('div');section.append(body);
  $('reason-section').before(section);
  let requestId=0;
  const ns='http://www.w3.org/2000/svg';
  function svgEl(tag,attrs,text){const e=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,v);if(text!==undefined)e.textContent=text;return e}
  function radar(axes){
    const svg=svgEl('svg',{viewBox:'0 0 400 360',role:'img','aria-label':'六维情感雷达图，空缺表示没有足够的明确正负评价'});svg.style.maxWidth='460px';svg.style.width='100%';
    const point=(i,r)=>[200+Math.sin(i*Math.PI/3)*r,180-Math.cos(i*Math.PI/3)*r];
    for(const r of [30,60,90,120])svg.append(svgEl('polygon',{points:axes.map((_,i)=>point(i,r).join(',')).join(' '),fill:'none',stroke:'#354665'}));
    axes.forEach((a,i)=>{const end=point(i,120),label=point(i,153);svg.append(svgEl('line',{x1:200,y1:180,x2:end[0],y2:end[1],stroke:'#354665'}));svg.append(svgEl('text',{x:label[0],y:label[1],'text-anchor':'middle',fill:'#d7e3fa','font-size':11},a.name.split(' / ')[0]));});
    const points=axes.map((a,i)=>a.radar_share===null?null:point(i,a.radar_share*120));
    points.forEach((p,i)=>{if(!p)return;const next=points[(i+1)%6];if(next)svg.append(svgEl('line',{x1:p[0],y1:p[1],x2:next[0],y2:next[1],stroke:'#46d9ba','stroke-width':2}));const dot=svgEl('circle',{cx:p[0],cy:p[1],r:4,fill:'#46d9ba'});dot.append(svgEl('title',{},axes[i].name+' '+pct(axes[i].positive_share)));svg.append(dot);});
    return svg;
  }
  function display(data){
    body.replaceChildren();
    body.append(element('p',`本次分析 ${data.audit.analyzed_reviews} 条去重非空评论。方面由词典定位，情感由中文评论模型判断；这是跨领域基线，尚未在游戏标注集上验证准确率。`));
    body.append(element('p','雷达图显示各方面明确正向/负向评价中的正向占比，不是游戏评分。混合态度、低置信结果不计入分母；少于5条明确评价的维度留空，具体数量见下表。'));
    body.append(radar(data.absa.axes));
    const wrap=element('div');wrap.className='scroll';const table=element('table'),head=element('thead'),hr=element('tr');for(const name of ['方面','正向','负向','混合','待判断','正向占比'])hr.append(element('th',name));head.append(hr);table.append(head);const tb=element('tbody');table.append(tb);for(const a of data.absa.axes)row(tb,[a.name,a.positive,a.negative,a.mixed,a.uncertain,pct(a.positive_share)]);wrap.append(table);body.append(wrap);
    const examples=element('details');examples.append(element('summary','查看方面评价的原文证据'));for(const a of data.absa.axes){if(!a.evidence.length)continue;examples.append(element('h3',a.name));for(const e of a.evidence){examples.append(element('p',`${e.polarity==='positive'?'正向':'负向'} · 评论 ${e.recommendationid}`),element('blockquote',e.evidence));}}body.append(examples);
    body.append(element('h3','好评与差评的独立主题建模'),element('p','下面的主题由 LDA 自动学习，标题是代表关键词，尚未经人工命名。好评中的主题不一定全是优点，差评中也可能包含赞扬。未归入主题的文本单独保留。'));
    for(const group of data.topics){body.append(element('h3',group.label==='recommended'?'推荐评论中的主题':'不推荐评论中的主题'));if(group.state!=='complete'){body.append(element('p',group.message));continue;}body.append(element('p',`合格评论 ${group.eligible_reviews} 条；归入展示主题 ${group.assigned_reviews} 条；未归入 ${group.unassigned_reviews} 条。`));for(const topic of group.topics){const box=element('div');box.className='reason-item';box.append(element('strong',topic.title),element('p',`${topic.count} 条 · 占该标签合格样本 ${pct(topic.share)}`),element('p','关键词：'+topic.keywords.join('、')));const evidence=element('details');evidence.append(element('summary','查看代表评论'));for(const item of topic.examples)evidence.append(element('blockquote',item.text),element('small','评论编号 '+item.recommendationid));box.append(evidence);body.append(box);}}
    const provenance=element('details');provenance.append(element('summary','分析来源与局限'));for(const item of data.limitations)provenance.append(element('p',item));provenance.append(element('p','模型：'+data.model.name),element('p','生成时间：'+new Date(data.generated_at).toLocaleString('zh-CN')));body.append(provenance);
  }
  window.renderAdvancedReview=async appid=>{const token=++requestId;status.textContent='正在加载方面情感和主题分析…';body.replaceChildren();try{const response=await fetch('/api/review-analysis/nlp/'+encodeURIComponent(appid));const payload=await response.json();if(token!==requestId)return;if(!response.ok){status.textContent=payload.detail||'增强分析暂不可用';return;}status.textContent='已加载模型分析试点结果';display(payload.data);}catch(error){if(token===requestId)status.textContent='增强分析暂不可用，基础分析仍可查看。';}};
  initialLoad.then(()=>{if($('game').value)window.renderAdvancedReview($('game').value);});
})();
