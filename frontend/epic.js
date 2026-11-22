/* Epic offer prices plus attributed EGData community and OpenCritic reviews. */
let epicRequest = 0;

function showEpic(appid, name){
  const dialog = document.getElementById('epic-dialog');
  dialog.dataset.appid = appid;
  dialog.dataset.name = name;
  document.getElementById('epic-title').textContent = `《${name}》Epic 价格与评价`;
  if(!dialog.open) dialog.showModal();
  loadEpic();
}

async function loadEpic(){
  const dialog = document.getElementById('epic-dialog');
  const appid = dialog.dataset.appid;
  if(!appid) return;
  const current = ++epicRequest;
  const box = document.getElementById('epic-content');
  box.innerHTML = '<div class="loading">正在查找 Epic 对应商品、地区价格和评论…</div>';
  try{
    const country = document.getElementById('epic-country').value;
    const j = await api(`/api/game/${encodeURIComponent(appid)}/epic?country=${country}`);
    if(current !== epicRequest || !dialog.open) return;
    const d = j.data;
    const fetched = new Date(d.fetched_at).toLocaleString('zh-CN');
    if(!d.matched){
      box.innerHTML = `<div class="empty">未找到与《${esc(d.steam_name)}》同名的 Epic 基础游戏商品。游戏可能未上架，或 Epic 使用了不同版本名称。</div>
        <p class="muted">为避免把 DLC 或其他版本的价格误当作本游戏，未展示不确定的匹配结果。</p>
        <a href="https://store.epicgames.com/zh-CN/browse?q=${encodeURIComponent(d.steam_name)}" target="_blank" rel="noopener noreferrer">到 Epic 商店搜索 ↗</a>`;
      return;
    }
    const offer=d.offer;
    const money=(minor,currency)=>new Intl.NumberFormat('zh-CN',{style:'currency',currency}).format(minor/100);
    const price=d.price;
    const priceHtml=price
      ? `<strong class="epic-price">${esc(money(price.current_minor,price.currency))}</strong>
          ${price.original_minor>price.current_minor?`<span class="epic-old">${esc(money(price.original_minor,price.currency))}</span> <span class="badge coop">-${price.discount_percent}%</span>`:''}
          <p class="muted">${esc(d.country)} 地区 · 价格记录更新于 ${esc(price.updated_at?new Date(price.updated_at).toLocaleString('zh-CN'):'未知')}</p>`
      : '<p class="muted">该地区暂无可确认的公开价格，可能未上架或暂不可售。</p>';
    const community=d.community_reviews.map(r=>`<div class="review-entry">
      <div class="row"><strong>${esc(r.title||'玩家评论')}</strong>
        <span class="muted">${r.rating==null?'':esc(r.rating)+' / 10 · '}${r.recommended===true?'推荐 · ':r.recommended===false?'不推荐 · ':''}${r.verified?'已验证拥有游戏 · ':''}${esc(r.created_at?new Date(r.created_at).toLocaleDateString('zh-CN'):'')}</span></div>
      <p>${esc(r.text)}</p></div>`).join('');
    const critics=d.critic_reviews.map(r=>`<div class="review-entry">
      <div class="row"><strong>${esc(r.outlet)}</strong>
        <span class="muted">${esc(r.author)}${r.score?.earned!=null&&r.score?.total!=null?' · '+esc(r.score.earned)+' / '+esc(r.score.total):''}</span></div>
      <p>${esc(r.text)}</p>
      ${r.url?`<a href="${esc(r.url)}" target="_blank" rel="noopener noreferrer">阅读原评论 ↗</a>`:''}</div>`).join('');
    const storeLink=offer.store_url?`<a href="${esc(offer.store_url)}" target="_blank" rel="noopener noreferrer">Epic 商品页 ↗</a> · `:'';
    const criticSummary=d.critic_summary?.average!=null
      ? `<p class="muted">媒体均分 ${esc(d.critic_summary.average)} / 100${d.critic_summary.recommend_percent!=null?' · '+esc(d.critic_summary.recommend_percent)+'% 媒体推荐':''}</p>`:'';
    box.innerHTML=`<p class="muted" style="margin-top:12px">匹配商品：《${esc(offer.title)}》 · 获取时间 ${esc(fetched)}<br>
        ${storeLink}<a href="${esc(offer.egdata_url)}" target="_blank" rel="noopener noreferrer">EGData 数据页 ↗</a></p>
      <section class="epic-section"><h3>Epic 商店价格</h3>${priceHtml}</section>
      <section class="epic-section"><h3>EGData 社区文字评论 ${d.community_review_total?`· ${d.community_review_total} 条`:''}</h3>
        <p class="muted">来自 EGData 独立社区，不是 Epic 官方玩家星级或 Steam 评论。</p>
        ${community||'<p class="muted">目前没有公开的 EGData 社区文字评论。</p>'}
        <p><a href="${esc(offer.egdata_url)}/reviews" target="_blank" rel="noopener noreferrer">查看 EGData 评论页 ↗</a></p></section>
      <section class="epic-section"><h3>OpenCritic 媒体短评</h3>
        <p class="muted">这是专业媒体评论，Epic 商品页也会展示；不代表 Epic 玩家评价。</p>
        ${criticSummary}${critics||'<p class="muted">当前商品没有可用的媒体短评。</p>'}
        ${d.critic_summary?.source_url?`<p><a href="${esc(d.critic_summary.source_url)}" target="_blank" rel="noopener noreferrer">查看 OpenCritic ↗</a></p>`:''}</section>
      ${d.warnings.length?`<p class="muted">${d.warnings.map(esc).join('；')}</p>`:''}`;
  }catch(e){
    if(current !== epicRequest || !dialog.open) return;
    box.innerHTML = `<div class="err">${esc(e.message)}</div><button type="button" class="btn ghost" onclick="loadEpic()">重试</button>`;
  }
}

document.addEventListener('click', e=>{
  const button=e.target.closest('.epic-trigger');
  if(!button) return;
  e.preventDefault();
  e.stopPropagation();
  showEpic(button.dataset.epicAppid,button.dataset.epicName);
}, true);
document.getElementById('epic-close').addEventListener('click',()=>document.getElementById('epic-dialog').close());
document.getElementById('epic-country').addEventListener('change',loadEpic);
