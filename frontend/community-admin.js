/* Visual community administration panel. */
'use strict';

(() => {
  const $ = id => document.getElementById(id);
  const TOKEN_KEY = 'pmg_admin_token';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const date = value => value ? new Date(value).toLocaleString('zh-CN') : '—';
  let activeTab = 'reports';
  let posts = [];
  let reports = [];
  let chatReports = [];
  let socialUsers = [];
  let releases = [];

  async function api(path, options = {}) {
    const headers = new Headers(options.headers || {});
    const token = sessionStorage.getItem(TOKEN_KEY);
    if (token) headers.set('Authorization', `Bearer ${token}`);
    if (options.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
    const response = await fetch(path, {...options, headers});
    let result = {};
    try { result = await response.json(); } catch (_) {}
    if (!response.ok) {
      if (response.status === 401) signOut();
      throw new Error(result.detail || `${response.status} ${response.statusText}`);
    }
    return result;
  }

  function showWorkspace(username) {
    $('login-panel').classList.add('hidden');
    $('workspace').classList.remove('hidden');
    $('logout').classList.remove('hidden');
    $('admin-name').textContent = `管理员 · ${username || 'admin'}`;
    loadAll();
  }

  function signOut() {
    sessionStorage.removeItem(TOKEN_KEY);
    $('workspace').classList.add('hidden');
    $('login-panel').classList.remove('hidden');
    $('logout').classList.add('hidden');
    $('admin-name').textContent = '';
  }

  async function loadAll() {
    $('workspace-status').textContent = '正在同步管理数据…';
    $('workspace-status').classList.remove('error');
    try {
      const [postData, reportData, pendingReportData, chatReportData, pendingChatReportData, userData, releaseData] = await Promise.all([
        api(`/api/admin/community/posts?status=${encodeURIComponent($('post-filter').value)}&q=${encodeURIComponent($('post-search').value.trim())}&limit=100`),
        api(`/api/admin/community/reports?status=${encodeURIComponent($('report-filter').value)}&limit=100`),
        api('/api/admin/community/reports?status=pending&limit=1'),
        api(`/api/admin/social/reports?status=${encodeURIComponent($('chat-report-filter').value)}&limit=100`),
        api('/api/admin/social/reports?status=pending&limit=1'),
        api(`/api/admin/social/users?status=${encodeURIComponent($('user-filter').value)}&limit=100`),
        api('/api/admin/app/releases?limit=20'),
      ]);
      posts = postData.items || [];
      reports = reportData.items || [];
      chatReports = chatReportData.items || [];
      socialUsers = userData.items || [];
      releases = releaseData.items || [];
      $('post-count').textContent = postData.total ?? posts.length;
      $('report-count').textContent = pendingReportData.total ?? 0;
      $('chat-report-count').textContent = pendingChatReportData.total ?? 0;
      renderPosts();
      renderReports();
      renderChatReports();
      renderSocialUsers();
      renderReleases();
      $('workspace-status').textContent = '数据已更新';
      setTimeout(() => { if ($('workspace-status').textContent === '数据已更新') $('workspace-status').textContent = ''; }, 1800);
    } catch (error) {
      $('workspace-status').textContent = error.message;
      $('workspace-status').classList.add('error');
      if (error.message.includes('403') || error.message.includes('尚未配置管理员')) signOut();
    }
  }

  function statusBadge(status) {
    const labels = {published:'已发布', hidden:'已隐藏', removed:'已移除'};
    const style = status === 'hidden' ? 'moderation-hidden' : status;
    return `<span class="badge ${esc(style)}">${esc(labels[status] || status)}</span>`;
  }

  function renderPosts() {
    const box = $('posts-list');
    if (!posts.length) { box.innerHTML = '<div class="empty">没有匹配的帖子。</div>'; return; }
    box.innerHTML = posts.map(post => {
      const featured = post.is_featured
        ? `<span class="badge active">人工推流中 · 至 ${esc(date(post.featured_until))} · 权重 ${esc(post.featured_weight)}</span>`
        : '<span class="badge">未推流</span>';
      return `<article class="item">
        <div class="item-head"><div class="grow"><h3>${esc(post.title)}</h3><div class="meta"><span>${esc(post.author_nickname || post.author_username)}</span><span>@${esc(post.author_username)}</span><span>${esc(date(post.created_at))}</span>${statusBadge(post.status)}<span class="badge">♥ ${esc(post.like_count)} · 评论 ${esc(post.comment_count)} · 待审举报 ${esc(post.pending_reports)}</span>${featured}</div></div></div>
        <div class="body">${esc(post.body)}</div>
        ${(post.tags || []).length ? `<div class="meta">标签：${post.tags.map(tag => `<span class="badge">${esc(tag)}</span>`).join(' ')}</div>` : ''}
        <div class="actions">
          ${post.status !== 'published' ? `<button class="btn good" type="button" data-post-status="published" data-post-id="${post.id}">发布 / 恢复</button>` : ''}
          ${post.status === 'published' ? `<button class="btn warn" type="button" data-post-status="hidden" data-post-id="${post.id}">隐藏帖子</button>` : ''}
          ${post.status !== 'removed' ? `<button class="btn danger" type="button" data-post-status="removed" data-post-id="${post.id}">移除帖子</button>` : ''}
        </div>
        ${post.status === 'published' ? `<form class="feature-form" data-feature-form="${post.id}">
          <strong>人工推流</strong><label>持续小时 <input name="hours" type="number" min="1" max="720" value="72"></label><label>权重 <input name="weight" type="number" min="1" max="100" value="25"></label>
          <button class="btn primary" type="submit" data-feature-enabled="true">推到推荐流</button>
          ${post.is_featured ? `<button class="btn" type="button" data-feature-off="${post.id}">取消推流</button>` : ''}
        </form>` : ''}
      </article>`;
    }).join('');
  }

  function renderReports() {
    const box = $('reports-list');
    if (!reports.length) { box.innerHTML = '<div class="empty">当前筛选下没有举报。</div>'; return; }
    const reasons = {spam:'垃圾广告', abuse:'违规内容', harassment:'骚扰或仇恨', misinformation:'虚假信息', other:'其他'};
    box.innerHTML = reports.map(report => {
      const state = report.status === 'pending' ? '<span class="badge pending">待处理</span>' : report.status === 'dismissed' ? '<span class="badge">已驳回</span>' : '<span class="badge active">已处理</span>';
      const actions = report.status === 'pending' ? `
        <button class="btn" type="button" data-report-action="dismiss" data-report-id="${report.id}">举报无效</button>
        <button class="btn warn" type="button" data-report-action="hide" data-report-id="${report.id}">隐藏帖子并结案</button>
        <button class="btn danger" type="button" data-report-action="remove" data-report-id="${report.id}">移除帖子并结案</button>
        ${report.post_status !== 'published' ? `<button class="btn good" type="button" data-report-action="restore" data-report-id="${report.id}">恢复帖子并结案</button>` : ''}` : '';
      return `<article class="item">
        <div class="item-head"><div class="grow"><h3>举报 #${report.id} · 《${esc(report.post_title)}》</h3><div class="meta"><span>原因：${esc(reasons[report.reason] || report.reason)}</span><span>举报人：${esc(report.reporter_nickname || report.reporter_username)}</span><span>${esc(date(report.created_at))}</span>${state}</div></div></div>
        <div class="report-detail"><div><strong>帖子作者：</strong>${esc(report.post_author_nickname || report.post_author_username)} · ${statusBadge(report.post_status)}</div><div style="margin-top:7px"><strong>帖子内容：</strong>${esc(report.post_body)}</div>${report.details ? `<div style="margin-top:7px"><strong>举报补充：</strong>${esc(report.details)}</div>` : ''}${report.resolution_note ? `<div style="margin-top:7px"><strong>处理备注：</strong>${esc(report.resolution_note)}</div>` : ''}</div>
        ${actions ? `<div class="actions">${actions}</div>` : ''}
      </article>`;
    }).join('');
  }

  function renderChatReports() {
    const box = $('chat-reports-list');
    if (!chatReports.length) { box.innerHTML = '<div class="empty">当前筛选下没有聊天举报。</div>'; return; }
    const reasons = {spam:'垃圾广告', abuse:'违规内容', harassment:'骚扰', threat:'威胁', other:'其他'};
    box.innerHTML = chatReports.map(report => {
      const state = report.status === 'pending' ? '<span class="badge pending">待处理</span>' : report.status === 'dismissed' ? '<span class="badge">已驳回</span>' : '<span class="badge active">已处理</span>';
      let actions = '';
      if (report.status === 'pending') {
        actions = '<button class="btn" type="button" data-chat-report-action="dismiss" data-chat-report-id="' + report.id + '">举报无效</button>'
          + '<button class="btn warn" type="button" data-chat-report-action="warn" data-chat-report-id="' + report.id + '">警告用户</button>'
          + '<select data-chat-ban-hours="' + report.id + '" style="width:120px"><option value="24">封禁 1 天</option><option value="72">封禁 3 天</option><option value="168">封禁 7 天</option><option value="720">封禁 30 天</option></select>'
          + '<button class="btn danger" type="button" data-chat-report-action="ban" data-chat-report-id="' + report.id + '">限时封禁</button>';
      }
      const unban = report.banned_until ? '<button class="btn good" type="button" data-unban-user="' + report.reported_user_id + '">立即解封</button>' : '';
      const detail = '<div class="report-detail"><div><strong>消息内容：</strong>' + esc(report.message_body) + '</div>'
        + (report.details ? '<div style="margin-top:7px"><strong>补充说明：</strong>' + esc(report.details) + '</div>' : '')
        + (report.ban_reason ? '<div style="margin-top:7px"><strong>当前封禁：</strong>' + esc(report.ban_reason) + ' · 至 ' + esc(date(report.banned_until)) + '</div>' : '')
        + (report.resolution_note ? '<div style="margin-top:7px"><strong>处理备注：</strong>' + esc(report.resolution_note) + '</div>' : '') + '</div>';
      return '<article class="item"><div class="item-head"><div class="grow"><h3>聊天举报 #' + report.id + '</h3><div class="meta"><span>原因：' + esc(reasons[report.reason] || report.reason) + '</span><span>举报人：' + esc(report.reporter_nickname || report.reporter_username) + '</span><span>被举报：' + esc(report.reported_nickname || report.reported_username) + '</span><span>' + esc(date(report.created_at)) + '</span>' + state + '</div></div></div>' + detail + ((actions || unban) ? '<div class="actions">' + actions + unban + '</div>' : '') + '</article>';
    }).join('');
  }

  function renderSocialUsers() {
    const box = $('users-list');
    if (!socialUsers.length) { box.innerHTML = '<div class="empty">没有符合条件的账号。</div>'; return; }
    box.innerHTML = socialUsers.map(user => {
      const banned = user.banned_until && new Date(user.banned_until) > new Date();
      const badge = banned ? '<span class="badge removed">封禁至 ' + esc(date(user.banned_until)) + '</span>' : '<span class="badge active">正常</span>';
      const action = banned ? '<div class="actions"><button class="btn good" type="button" data-unban-user="' + user.id + '">解封账号</button></div>' : '';
      const note = user.last_warning_note ? '<div class="report-detail">最近警告：' + esc(user.last_warning_note) + '</div>' : '';
      return '<article class="item"><div class="item-head"><div class="grow"><h3>' + esc(user.nickname || user.username) + '</h3><div class="meta"><span>@' + esc(user.username) + '</span><span>警告 ' + esc(user.warning_count || 0) + ' 次</span>' + badge + '</div></div></div>' + note + action + '</article>';
    }).join('');
  }

  function renderReleases() {
    const current = releases.find(item => item.is_current) || releases[0];
    $('release-current').innerHTML = current
      ? '<h3>当前版本 ' + esc(current.version) + '</h3><p class="note">发布时间：' + esc(date(current.published_at)) + '</p><div class="report-detail">' + esc(current.notes || '暂无版本说明') + '</div>' + (current.apk_url ? '<p style="margin-top:8px"><a href="' + esc(current.apk_url) + '" target="_blank" rel="noopener">APK 下载地址 ↗</a></p>' : '')
      : '<div class="empty">尚未发布版本记录。</div>';
    $('release-history').innerHTML = releases.map(item => '<article class="item"><div class="meta"><strong>' + esc(item.version) + '</strong><span>' + esc(date(item.published_at)) + '</span>' + (item.is_current ? '<span class="badge active">当前版本</span>' : '') + '</div><div class="note" style="margin-top:6px">' + esc(item.notes || '') + '</div></article>').join('');
  }

  $('login-form').addEventListener('submit', async event => {
    event.preventDefault();
    $('login-button').disabled = true;
    $('login-error').textContent = '正在登录…';
    $('login-error').classList.remove('error');
    try {
      const response = await fetch('/api/auth/login', {
        method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify({account:$('account').value.trim(),password:$('password').value}),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || '登录失败');
      sessionStorage.setItem(TOKEN_KEY, result.data.token);
      $('password').value = '';
      const check = await api('/api/admin/community/reports?status=pending&limit=1');
      $('login-error').textContent = '';
      showWorkspace(result.data.user?.username);
    } catch (error) {
      sessionStorage.removeItem(TOKEN_KEY);
      $('login-error').textContent = error.message.includes('403') ? '该账号不是管理员，请确认服务端管理员配置。' : error.message;
      $('login-error').classList.add('error');
    } finally {
      $('login-button').disabled = false;
    }
  });

  document.querySelectorAll('[data-tab]').forEach(button => button.addEventListener('click', () => {
    activeTab = button.dataset.tab;
    document.querySelectorAll('[data-tab]').forEach(tab => tab.classList.toggle('on', tab === button));
    $('reports-view').classList.toggle('hidden', activeTab !== 'reports');
    $('posts-view').classList.toggle('hidden', activeTab !== 'posts');
      $('chat-reports-view').classList.toggle('hidden', activeTab !== 'chat-reports');
      $('users-view').classList.toggle('hidden', activeTab !== 'users');
      $('release-view').classList.toggle('hidden', activeTab !== 'release');
    loadAll();
  }));

  document.addEventListener('click', async event => {
    const statusButton = event.target.closest('[data-post-status]');
    const reportButton = event.target.closest('[data-report-action]');
    const featureOff = event.target.closest('[data-feature-off]');
    const chatReportButton = event.target.closest('[data-chat-report-action]');
    const unbanButton = event.target.closest('[data-unban-user]');
    if (!statusButton && !reportButton && !featureOff && !chatReportButton && !unbanButton) return;
    const button = statusButton || reportButton || featureOff || chatReportButton || unbanButton;
    button.disabled = true;
    try {
      if (statusButton) {
        await api(`/api/admin/community/posts/${statusButton.dataset.postId}/status`, {method:'PUT',body:JSON.stringify({status:statusButton.dataset.postStatus})});
      } else if (reportButton) {
        const action = reportButton.dataset.reportAction;
        const notes = {dismiss:'经管理员审核，举报未成立',hide:'经管理员审核，已隐藏帖子',remove:'经管理员审核，已移除帖子',restore:'经管理员审核，已恢复帖子'};
        await api(`/api/admin/community/reports/${reportButton.dataset.reportId}/resolve`, {method:'POST',body:JSON.stringify({action,note:notes[action] || ''})});
      } else if (chatReportButton) {
        const action = chatReportButton.dataset.chatReportAction;
        const hours = Number(document.querySelector('[data-chat-ban-hours="' + chatReportButton.dataset.chatReportId + '"]')?.value || 24);
        const notes = {dismiss:'经管理员审核，举报未成立',warn:'经管理员审核，已对用户发出警告',ban:'经管理员审核，用户被限时封禁'};
        await api(`/api/admin/social/reports/${chatReportButton.dataset.chatReportId}/resolve`, {method:'POST',body:JSON.stringify({action,note:notes[action] || '',duration_hours:hours})});
      } else if (unbanButton) {
        await api(`/api/admin/social/users/${unbanButton.dataset.unbanUser}/unban`, {method:'POST'});
      } else {
        await api(`/api/admin/community/posts/${featureOff.dataset.featureOff}/feature`, {method:'PUT',body:JSON.stringify({enabled:false})});
      }
      await loadAll();
    } catch (error) {
      $('workspace-status').textContent = error.message;
      $('workspace-status').classList.add('error');
    } finally {
      button.disabled = false;
    }
  });

  document.addEventListener('submit', async event => {
    const form = event.target.closest('[data-feature-form]');
    if (!form) return;
    event.preventDefault();
    const submit = form.querySelector('[data-feature-enabled]');
    submit.disabled = true;
    try {
      await api(`/api/admin/community/posts/${form.dataset.featureForm}/feature`, {
        method:'PUT',
        body:JSON.stringify({enabled:true,hours:Number(form.hours.value),weight:Number(form.weight.value)}),
      });
      await loadAll();
    } catch (error) {
      $('workspace-status').textContent = error.message;
      $('workspace-status').classList.add('error');
    } finally { submit.disabled = false; }
  });

  $('report-filter').addEventListener('change', loadAll);
  $('chat-report-filter').addEventListener('change', loadAll);
  $('user-filter').addEventListener('change', loadAll);
  $('search-users').addEventListener('click', loadAll);
  $('post-filter').addEventListener('change', loadAll);
  $('search-posts').addEventListener('click', loadAll);
  $('post-search').addEventListener('keydown', event => { if (event.key === 'Enter') loadAll(); });
  $('refresh').addEventListener('click', loadAll);
  $('logout').addEventListener('click', signOut);

  $('release-form').addEventListener('submit', async event => {
    event.preventDefault();
    const button = event.target.querySelector('button[type="submit"]');
    const status = $('release-form-status');
    button.disabled = true;
    status.className = 'status';
    status.textContent = '正在发布版本…';
    try {
      await api('/api/admin/app/releases', {
        method: 'POST',
        body: JSON.stringify({
          version: $('release-version').value.trim(),
          notes: $('release-notes').value.trim(),
          apk_url: $('release-apk-url').value.trim() || null,
        }),
      });
      $('release-form').reset();
      await loadAll();
      status.textContent = '应用版本已发布，玩家端下次打开时会收到更新提示。';
    } catch (error) {
      status.textContent = '发布失败：' + error.message;
      status.classList.add('error');
    } finally { button.disabled = false; }
  });

  const token = sessionStorage.getItem(TOKEN_KEY);
  if (token) {
    api('/api/admin/community/reports?status=pending&limit=1')
      .then(() => showWorkspace('admin'))
      .catch(() => sessionStorage.removeItem(TOKEN_KEY));
  }
})();
