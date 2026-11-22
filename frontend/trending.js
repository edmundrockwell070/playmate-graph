/* Poll the simulated rolling-window leaderboard only while its view is open. */
let trendLoading = false;
let trendPaused = false;
let trendLoaded = false;
let trendSource = 'local';
let trendRequest = 0;

function trendSparkline(samples){
  const values = samples.map(Number).filter(Number.isFinite);
  if(!values.length) return '';
  const low = Math.min(...values), high = Math.max(...values);
  const range = Math.max(1,high-low);
  const points = values.map((value,i)=>
    `${(i*118/Math.max(1,values.length-1)).toFixed(1)},${(29-(value-low)/range*24).toFixed(1)}`).join(' ');
  return `<svg class="trend-spark" viewBox="0 0 120 34" aria-hidden="true">
    <polyline points="${points}" fill="none" stroke="#22d3a6" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
}

function renderTrending(data){
  const time = new Date(data.as_of).toLocaleTimeString('zh-CN');
  const isSpark = trendSource === 'spark';
  document.getElementById('trend-metrics').innerHTML = `
    <span><b>${data.covered_games.toLocaleString()}</b> 款游戏参与模拟</span>
    <span><b>${data.simulated_events.toLocaleString()}</b> 条窗口内模拟活动</span>
    <span><b>${data.window_seconds}</b> 秒滑动窗口</span>
    <span><b>${data.tick_seconds}</b> 秒${isSpark?'目标刷新':'更新'}间隔</span>
    ${isSpark?`<span><b>${data.age_seconds}</b> 秒事件延迟</span>`:''}`;
  document.getElementById('trend-status').textContent =
    `${isSpark?'Spark 窗口':'模拟批次'} ${time} · ${trendPaused?'已暂停自动更新':'自动更新中'}`;
  document.getElementById('trend-list').innerHTML = data.items.map(item=>{
    const movement = item.previous_rank>data.items.length ? '<span class="trend-up">新上榜</span>'
      : item.rank_change>0 ? `<span class="trend-up">↑ ${item.rank_change}</span>`
      : item.rank_change<0 ? `<span class="trend-down">↓ ${-item.rank_change}</span>`
      : '<span class="trend-flat">—</span>';
    return `<button type="button" class="trend-row" data-trend-appid="${esc(item.appid)}" aria-label="第 ${item.rank} 名，${esc(item.name)}，模拟热度 ${item.heat}，查看游戏详情">
      <span class="trend-rank">${item.rank}</span>
      <span><strong>${esc(item.name)}</strong><small>历史采集 CCU ${item.baseline_ccu.toLocaleString()}，仅作模拟基线</small></span>
      <span>${movement}<small>较上批次</small></span>
      <span class="trend-heat">${item.heat.toLocaleString()}<small>模拟热度分</small></span>
      <span class="trend-detail">${trendSparkline(item.trend)}<small>浏览 ${item.simulated_views} · 收藏 ${item.simulated_wishlists} · 开玩 ${item.simulated_plays}</small></span>
    </button>`;
  }).join('') || '<div class="empty">暂无可排行的游戏</div>';
}

async function loadTrending(){
  if(trendLoading) return;
  trendLoading = true;
  const source = trendSource;
  const request = ++trendRequest;
  document.getElementById('trend-refresh').disabled = true;
  if(!trendLoaded) document.getElementById('trend-list').innerHTML = '<div class="loading">正在生成模拟活动窗口…</div>';
  try{
    const response = await api(source==='spark'?'/api/trending/spark?limit=20':'/api/trending?limit=20');
    if(request !== trendRequest) return;
    if(response.data.simulation !== true) throw new Error('榜单未标记为模拟数据');
    if(source==='spark' && response.data.engine !== 'spark_structured_streaming')
      throw new Error('结果不是 Spark 流式作业产出的数据');
    renderTrending(response.data);
    trendLoaded = true;
  }catch(e){
    if(request !== trendRequest) return;
    document.getElementById('trend-status').textContent = `热度榜更新失败：${e.message}。可点击“立即刷新”重试。`;
    if(!trendLoaded) document.getElementById('trend-list').innerHTML =
      `<div class="empty">${source==='spark'?'请使用完整模式网站（8011），双击 D:\\PlayMateGraph\\启动 Spark 热度榜.cmd，并等待首批计算完成。':'暂时无法加载模拟热度榜'}</div>`;
  }finally{
    if(request === trendRequest){
      trendLoading = false;
      document.getElementById('trend-refresh').disabled = false;
    }
  }
}

document.querySelector('nav [data-view="trending"]').addEventListener('click',loadTrending);
document.querySelectorAll('[data-trend-source]').forEach(button=>button.addEventListener('click',()=>{
  if(button.dataset.trendSource===trendSource) return;
  trendSource = button.dataset.trendSource;
  trendRequest++;
  trendLoading = false;
  trendLoaded = false;
  document.querySelectorAll('[data-trend-source]').forEach(item=>
    item.setAttribute('aria-pressed',String(item.dataset.trendSource===trendSource)));
  document.getElementById('trend-engine-note').textContent = trendSource==='spark'
    ? 'Spark 模式：请使用完整模式网站（8011），再启动 D:\\PlayMateGraph\\启动 Spark 热度榜.cmd；独立进程以事件时间窗口和检查点计算，首次结果可能需要几十秒。'
    : '单机模式：页面请求时生成模拟批次并聚合，不需要额外进程。';
  document.getElementById('trend-chart-note').textContent = trendSource==='spark'
    ? '小折线展示最近若干 Spark 批次的窗口热度。'
    : '小折线展示每 5 秒的模拟热度。';
  document.getElementById('trend-metrics').innerHTML = '';
  document.getElementById('trend-list').innerHTML = '<div class="loading">正在加载所选计算方式…</div>';
  loadTrending();
}));
document.getElementById('trend-refresh').addEventListener('click',loadTrending);
document.getElementById('trend-pause').addEventListener('click',()=>{
  trendPaused = !trendPaused;
  document.getElementById('trend-pause').textContent = trendPaused?'继续更新':'暂停更新';
  document.getElementById('trend-status').textContent = trendPaused?'已暂停自动更新':'自动更新中';
  if(!trendPaused) loadTrending();
});
document.getElementById('trend-list').addEventListener('click',e=>{
  const item=e.target.closest('[data-trend-appid]');
  if(item) openGameDetail(item.dataset.trendAppid);
});
window.setInterval(()=>{
  if(!trendPaused && !document.hidden && document.querySelector('nav [data-view="trending"]').classList.contains('on'))
    loadTrending();
},5000);
