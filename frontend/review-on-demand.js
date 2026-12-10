'use strict';
(() => {
  let pollTimer, retryTimer, currentApp;
  const active = new Set(['queued', 'resolving', 'collecting', 'analyzing']);
  const labels = {queued:'排队中', resolving:'确认游戏', collecting:'采集中', analyzing:'分析中', complete:'已完成', empty:'暂无中文评论', paused:'已暂停', failed:'未完成', interrupted:'等待继续'};
  async function api(url, options = {}) {
    const response = await fetch(url, {...options, cache:'no-store', signal:AbortSignal.timeout(35000)});
    const payload = await response.json();
    if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : '请求未完成，请稍后重试');
    return payload.data;
  }
  function storeJob(appid) {
    try {
      if (appid) sessionStorage.setItem('review-collection-appid', appid);
      else sessionStorage.removeItem('review-collection-appid');
    } catch (_) {}
  }
  function selectJob(item) {
    clearTimeout(pollTimer);
    clearTimeout(retryTimer);
    currentApp = item;
    return beginReview();
  }
  async function result(appid, token) {
    const data = await api('/api/review-analysis/result/' + encodeURIComponent(appid));
    if (token === reviewRequest) showReport(data, appid);
  }
  function drawJob(job) {
    $('collection-panel').hidden = false;
    $('collection-title').textContent = `${job.name || job.appid} · ${labels[job.state] || job.state}`;
    $('collection-progress').max = Math.max(job.target || 300, job.count || 0);
    $('collection-progress').value = job.count || 0;
    const until = job.retry_at ? ` 可重试时间：${new Date(job.retry_at * 1000).toLocaleString('zh-CN')}。` : '';
    $('collection-status').textContent = `已保存 ${job.count || 0} 条评论。${job.message || ''}${until}`;
    const canResume = ['paused', 'failed', 'interrupted'].includes(job.state);
    $('collection-resume').textContent = '从断点继续';
    $('collection-resume').hidden = !canResume;
    $('collection-resume').disabled = !!job.retry_at && job.retry_at * 1000 > Date.now();
    clearTimeout(retryTimer);
    if (canResume && $('collection-resume').disabled) retryTimer = setTimeout(() => { $('collection-resume').disabled = false; }, Math.min(86400000, job.retry_at * 1000 - Date.now() + 100));
  }
  async function follow(appid, token, initial) {
    if (token !== reviewRequest) return;
    try {
      const job = initial || await api('/api/review-analysis/jobs/' + encodeURIComponent(appid));
      if (token !== reviewRequest) return;
      drawJob(job);
      if (job.state === 'complete') await result(appid, token);
      else if (active.has(job.state)) pollTimer = setTimeout(() => follow(appid, token), 2500);
    } catch (error) {
      if (token !== reviewRequest) return;
      $('collection-status').textContent = '暂时无法读取进度：' + error.message + '。稍后自动重连，已提交的任务不会重复启动。';
      pollTimer = setTimeout(() => follow(appid, token), 10000);
    }
  }
  async function start(item) {
    const {appid, name, name_zh, has_analysis: saved} = item;
    const token = selectJob(item);
    const gameName = name_zh || name || 'AppID ' + appid;
    storeJob(null);
    $('collection-resume').disabled = true;
    $('collection-panel').hidden = false;
    $('collection-title').textContent = gameName + (saved ? ' · 正在读取分析…' : ' · 正在提交分析请求…');
    $('collection-status').textContent = '';
    $('collection-progress').value = 0; $('collection-resume').hidden = true;
    try {
      if (saved) {
        await result(appid, token);
        if (token === reviewRequest) $('collection-panel').hidden = true;
        return;
      }
      const job = await api('/api/review-analysis/jobs', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({appid})});
      if (token !== reviewRequest) return;
      if (!job.cached) storeJob(appid);
      await follow(appid, token, job);
    } catch (error) {
      if (token !== reviewRequest) return;
      $('collection-status').textContent = (saved ? '暂时无法读取分析：' : '暂时无法提交：') + error.message;
      $('collection-resume').textContent = saved ? '重试读取' : '从断点继续';
      $('collection-resume').hidden = false; $('collection-resume').disabled = false;
    }
  }
  let searchGeneration = 0;
  async function search(online = false) {
    const query = $('review-query').value.trim();
    if (!query) { $('search-status').textContent = '请输入游戏名或 Steam AppID。'; return; }
    const token = ++searchGeneration;
    $('search-submit').disabled = true; $('search-steam').disabled = true;
    $('search-status').textContent = '正在查找游戏，请稍候…'; $('search-results').replaceChildren();
    try {
      const data = await api('/api/review-analysis/search?q=' + encodeURIComponent(query) + '&online=' + online);
      if (token !== searchGeneration) return;
      $('search-status').textContent = (data.items.length ? '请确认具体游戏后查看或开始采集。' : '没有找到匹配游戏，可缩短关键词、输入 Steam AppID，或在 Steam 中搜索。') + (data.warning ? ' ' + data.warning : '');
      for (const item of data.items) {
        const card = element('div'); card.className = 'search-hit';
        const description = element('div');
        const subtitle = item.name_zh && item.name_zh !== item.name ? item.name + ' · ' : '';
        description.append(element('strong', item.name_zh || item.name), element('small', subtitle + 'Steam AppID ' + item.appid));
        const button = element('button', item.has_analysis ? '查看已有分析' : '采集并分析（最多300条）');
        button.type = 'button'; button.addEventListener('click', () => start(item));
        card.append(description, button); $('search-results').append(card);
      }
    } catch (error) { if (token === searchGeneration) $('search-status').textContent = '搜索失败：' + error.message; }
    finally { if (token === searchGeneration) { $('search-submit').disabled = false; $('search-steam').disabled = false; } }
  }
  $('review-search').addEventListener('submit', event => { event.preventDefault(); search(); });
  $('search-steam').addEventListener('click', () => search(true));
  $('collection-resume').addEventListener('click', () => { if (currentApp) start(currentApp); });
  $('show-catalog').addEventListener('click', () => {
    clearTimeout(pollTimer);
    clearTimeout(retryTimer);
    $('collection-panel').hidden = true;
    storeJob(null);
    load();
  });
  const initialLoad = load();
  const startupRequest = reviewRequest;
  initialLoad.then(() => { try {
    if (startupRequest !== reviewRequest) return;
    const saved = sessionStorage.getItem('review-collection-appid');
    if (saved && /^\d{1,10}$/.test(saved)) {
      const token = selectJob({appid:saved});
      $('collection-panel').hidden = false;
      $('collection-title').textContent = 'AppID ' + saved + ' · 正在恢复采集进度…';
      follow(saved, token);
    }
  } catch (_) {} });
})();
