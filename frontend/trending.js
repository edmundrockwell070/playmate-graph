/* Read the Spark snapshot while the Steam online board is visible. */
let trendLoading = false;
let trendPaused = false;
let trendLoaded = false;

function trendSparkline(samples){
  if(samples.length < 2) return '';
  const times = samples.map(sample => Date.parse(sample.at));
  const values = samples.map(sample => sample.players);
  const low = Math.min(...values), high = Math.max(...values);
  const range = Math.max(1, high - low);
  const duration = Math.max(1, times.at(-1) - times[0]);
  const points = values.map((value, i) =>
    `${((times[i] - times[0]) * 118 / duration + 1).toFixed(1)},${(29 - (value - low) / range * 24).toFixed(1)}`).join(' ');
  return `<svg class="trend-spark" viewBox="0 0 120 34" aria-hidden="true">
    <polyline points="${points}" fill="none" stroke="#22d3a6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
}

function renderTrending(data){
  const list = document.getElementById('trend-list');
  const attempt = data.latest_attempt;
  const time = new Date(attempt.checked_at).toLocaleTimeString('zh-CN');
  const coverage = data.coverage;
  const previousRound = coverage && data.as_of !== attempt.checked_at;
  const interval = data.interval_seconds % 60 === 0 ? `${data.interval_seconds / 60} 分钟` : `${data.interval_seconds} 秒`;
  document.getElementById('trend-metrics').innerHTML = `
    <span><b>${attempt.covered_games} / ${attempt.scheduled_games}</b> 款本轮采集成功</span>
    <span>目标采集间隔 <b>${interval}</b></span>
    ${attempt.failed_games ? `<span><b>${attempt.failed_games}</b> 款本轮未取得数据</span>` : ''}`;

  const state = trendPaused ? ' · 自动刷新已暂停' : '';
  let status = `最近采集 ${time}${state}`;
  if (!coverage) status = `${time} 这轮没有取得在线人数${state}`;
  else if (previousRound) {
    const board = coverage.failed_games ? '最近可用榜单' : '完整榜单';
    const warning = data.stale ? '（数据已过期）' : '';
    status = `本轮仅取得 ${attempt.covered_games}/${attempt.scheduled_games} 款数据 · 显示 ${new Date(data.as_of).toLocaleString('zh-CN')} 的${board}${warning}${state}`;
  }
  else if (data.stale) {
    status = `数据已过期 · 显示 ${new Date(data.as_of).toLocaleString('zh-CN')} 的最近可用结果${state}`;
  } else if (attempt.failed_games) status = `最近采集 ${time} · 部分游戏暂不可用${state}`;
  document.getElementById('trend-status').textContent = status;
  list.innerHTML = data.items.map(item => {
    const movement = item.rank_change > 0 ? `<span class="trend-up">↑ ${item.rank_change}</span>`
      : item.rank_change < 0 ? `<span class="trend-down">↓ ${-item.rank_change}</span>`
      : '<span class="trend-flat">—</span>';
    const samples = item.trend;
    const difference = samples.length >= 2 ? item.players - samples.at(-2).players : null;
    const history = difference === null ? '等待下一次采集' :
      `${samples.length} 次采样 · 较上次 ${difference > 0 ? '+' : ''}${difference.toLocaleString('zh-CN')} 人`;
    const sampledAt = new Date(item.observed_at).toLocaleTimeString('zh-CN');
    const content = `
      <span class="trend-rank">${item.rank}</span>
      <span><strong>${esc(item.name)}</strong><small>${sampledAt} 采集</small></span>
      <span>${movement}<small>${item.previous_rank == null ? '暂无可比名次' : '较上一可比轮'}</small></span>
      <span class="trend-heat">${item.players.toLocaleString('zh-CN')}<small>${data.stale || previousRound ? '上次在线人数' : '在线人数'}</small></span>
      <span class="trend-detail">${trendSparkline(samples)}<small>${history}</small></span>
    `;
    const label = `第 ${item.rank} 名，${esc(item.name)}，在线 ${item.players} 人`;
    if(item.catalog_game === false)
      return `<a class="trend-row" href="https://store.steampowered.com/app/${encodeURIComponent(item.appid)}/" target="_blank" rel="noopener" aria-label="${label}，打开 Steam 商店">${content}</a>`;
    return `<button type="button" class="trend-row" data-trend-appid="${esc(item.appid)}" aria-label="${label}，查看游戏详情">${content}</button>`;
  }).join('') || '<div class="empty">暂无排行，等待下一轮 Steam 采集。</div>';
}

async function loadTrending(){
  if(trendLoading) return;
  trendLoading = true;
  const refresh = document.getElementById('trend-refresh');
  const list = document.getElementById('trend-list');
  refresh.disabled = true;
  if(!trendLoaded) list.innerHTML = '<div class="loading">正在读取 Steam 在线人数快照…</div>';
  try{
    const response = await api('/api/trending?limit=20');
    if(response.data.data_kind !== 'steam_current_players' ||
       response.data.engine !== 'spark_structured_streaming') throw new Error('榜单来源无法确认');
    renderTrending(response.data);
    trendLoaded = true;
  }catch(error){
    document.getElementById('trend-status').textContent =
      `暂时无法更新榜单：${error.message}${trendLoaded ? ' · 下方为上次显示的数据' : ''}`;
    if(!trendLoaded) list.innerHTML =
      '<div class="empty">请启动「启动 Spark 热度榜」并等待首轮采集完成。</div>';
  }finally{
    trendLoading = false;
    refresh.disabled = false;
  }
}

const trendTab = document.querySelector('nav [data-view="trending"]');
trendTab.addEventListener('click',loadTrending);
document.getElementById('trend-refresh').addEventListener('click',loadTrending);
document.getElementById('trend-pause').addEventListener('click',()=>{
  trendPaused = !trendPaused;
  document.getElementById('trend-pause').textContent = trendPaused ? '继续更新' : '暂停更新';
  if(!trendPaused) loadTrending();
  else {
    const status = document.getElementById('trend-status');
    if (!status.textContent.includes('自动刷新已暂停')) status.textContent += ' · 自动刷新已暂停';
  }
});
document.getElementById('trend-list').addEventListener('click',event=>{
  const item = event.target.closest('[data-trend-appid]');
  if(item) openGameDetail(item.dataset.trendAppid);
});
window.setInterval(()=>{
  if(!trendPaused && !document.hidden && trendTab.classList.contains('on'))
    loadTrending();
},10000);

function openLinkedTrend(){
  if(window.location.hash === '#trending') trendTab.click();
}

window.addEventListener('hashchange', openLinkedTrend);
openLinkedTrend();
