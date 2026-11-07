/* 搜索条件提交后固定到分页请求；版本号阻止过期响应覆盖新查询。 */
let catalogParams = null;
let catalogVersion = 0;
let catalogInitialized = false;
const catalogForm = $('catalog-form');
const genreLabels = {Action:'动作',Adventure:'冒险',RPG:'角色扮演',Strategy:'策略',Simulation:'模拟',
  Casual:'休闲',Indie:'独立',Sports:'体育',Racing:'竞速','Free To Play':'免费游玩',
  'Massively Multiplayer':'大型多人在线','Early Access':'抢先体验'};
const genreText = g => genreLabels[g] ? `${genreLabels[g]} · ${g}` : g;
const usd = p => p == null ? '价格未知' : p === 0 ? '免费' : `US$ ${p.toFixed(2)}`;

async function initCatalog(){
  if(catalogInitialized) return;
  catalogInitialized = true;
  try{
    const j = await api('/api/catalog/facets');
    $('catalog-genre').innerHTML = '<option value="">全部类型</option>' + j.data.genres.map(g=>
      `<option value="${esc(g.name)}">${esc(genreText(g.name))}（${g.count}）</option>`).join('');
    submitCatalog();
  }catch(e){
    catalogInitialized = false;
    $('catalog-hint').textContent = `类型加载失败：${e.message}。再次点击此页可重试。`;
  }
}
document.querySelector('nav [data-view="catalog"]').addEventListener('click',initCatalog);

function syncCatalogPrice(){
  const mode = $('catalog-mode').value;
  const disabled = mode === 'free' || mode === 'unknown';
  for(const id of ['catalog-min','catalog-max']){
    $(id).disabled = disabled;
    if(disabled) $(id).value = '';
  }
}
$('catalog-mode').onchange = syncCatalogPrice;
catalogForm.onsubmit = e=>{e.preventDefault();submitCatalog();};
catalogForm.onreset = ()=>setTimeout(()=>{syncCatalogPrice();submitCatalog();},0);
function submitCatalog(){
  catalogVersion++;
  $('catalog-out').innerHTML = '';
  const data = new FormData(catalogForm);
  const low = data.get('min_price'), high = data.get('max_price');
  if(low && high && Number(low)>Number(high)){
    $('catalog-hint').textContent = '最低价格不能高于最高价格，请调整后重新搜索。';
    return;
  }
  catalogParams = new URLSearchParams();
  for(const [key,value] of data) if(value !== '') catalogParams.set(key,value);
  loadCatalogPage(1);
}

async function loadCatalogPage(page){
  const version = ++catalogVersion;
  const params = new URLSearchParams(catalogParams);
  params.set('page',page);
  $('catalog-hint').textContent = '正在筛选游戏并统计全部匹配结果…';
  $('catalog-out').innerHTML = '';
  try{
    const j = await api('/api/catalog/search?' + params);
    if(version!==catalogVersion) return;
    const d=j.data, s=d.stats;
    $('catalog-hint').textContent = `找到 ${d.total} 款游戏 · ${j.meta.cost_ms} ms · 类型可交叉归属`;
    const maxBand = Math.max(1,...s.price_bands.map(b=>b.count));
    const stats = `<div class="card"><h2>当前筛选的数据概览</h2>
      <p class="muted">共 ${d.total} 款 · 可联机 ${s.coop_games} 款 · 已知价格 ${s.known_prices} 款 · 未知价格 ${s.unknown_prices} 款<br>
      已知价格均价（含免费游戏）：<b>${s.average_price==null?'暂无':usd(s.average_price)}</b></p>
      <div class="grid2" style="margin-top:14px"><div><p class="muted">价格分布（全部匹配游戏）</p>
      ${s.price_bands.map(b=>`<div class="row" style="margin-top:8px"><span class="muted" style="width:145px">${esc(b.name)}</span><progress max="${maxBand}" value="${b.count}" aria-label="${esc(b.name)} ${b.count} 款" style="flex:1;min-width:50px;accent-color:var(--acc2)"></progress><span class="muted">${b.count}</span></div>`).join('')}</div>
      <div><p class="muted">类型分布（同一游戏可属于多个类型）</p><div class="tags">${s.genres.slice(0,10).map(g=>`<span class="tag">${esc(genreText(g.name))} · ${g.count}</span>`).join('') || '<span class="muted">暂无数据</span>'}</div></div></div></div>`;
    const list = d.items.map((it,i)=>gameCard(it,(d.page-1)*d.page_size+i,{
      extra:`<div class="sub" style="margin-top:8px"><b>${usd(it.price_usd)}</b> · ${esc(it.genres.map(genreText).join(' / '))}<br>${it.review_total||0} 条评价</div>
      <button type="button" class="btn ghost catalog-similar" data-appid="${esc(it.appid)}" style="margin-top:8px">查看相似游戏推荐 →</button>`
    })).join('');
    $('catalog-out').innerHTML = stats + `<div class="card"><h2>搜索结果</h2>${list?`<div class="list">${list}</div>`:'<div class="empty">没有符合条件的游戏，试试放宽价格范围或更换类型。</div>'}
      <div class="row" style="margin-top:16px"><button type="button" class="btn ghost" id="catalog-prev" ${d.page<=1?'disabled':''}>上一页</button>
      <span class="muted">第 ${d.pages?d.page:0} / ${d.pages} 页</span><button type="button" class="btn ghost" id="catalog-next" ${d.page>=d.pages?'disabled':''}>下一页</button></div></div>`;
    $('catalog-prev').onclick=()=>loadCatalogPage(d.page-1);
    $('catalog-next').onclick=()=>loadCatalogPage(d.page+1);
    document.querySelectorAll('.catalog-similar').forEach(b=>b.onclick=()=>{
      document.querySelector('nav [data-view="rec"]').click();
      loadRec(b.dataset.appid);
    });
  }catch(e){
    if(version!==catalogVersion) return;
    $('catalog-hint').textContent = '搜索失败，请点击“搜索游戏”重试。';
    $('catalog-out').innerHTML = `<div class="card err">${esc(e.message)}</div>`;
  }
}
