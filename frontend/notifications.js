/* Official notifications center: admin warnings, ban/unban notices, post moderation, and report results. */
'use strict';

(() => {
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[c]));
  const auth = window.PMG_AUTH;
  const view = $('v-notifications');
  if (!auth || !view) return;

  let items = [];
  let unreadCount = 0;
  let filterMode = 'all';
  let loading = false;
  let dismissedAlertId = 0;
  let pollTimer = null;

  const KIND_META = {
    warning: {label: '官方警告', cls: 'warn'},
    ban: {label: '封禁通知', cls: 'bad'},
    unban: {label: '解封通知', cls: 'good'},
    post_moderation: {label: '帖子处理', cls: 'warn'},
    report_result: {label: '举报反馈', cls: 'info'},
    system: {label: '系统通知', cls: 'info'},
  };

  function updateNavBadge() {
    const nav = document.querySelector('nav [data-view="notifications"]');
    if (nav) nav.textContent = unreadCount > 0 ? `🔔 官方通知 · ${unreadCount}` : '🔔 官方通知';
    window.dispatchEvent(new CustomEvent('pmg:nav-updated'));
  }

  function renderWarningSummary() {
    const box = $('notif-warning-summary');
    if (!box) return;
    const user = auth.getUser();
    const mod = user?.moderation;
    if (!user || !mod || !mod.warning_count) {
      box.hidden = true;
      box.innerHTML = '';
      return;
    }
    const when = mod.last_warning_at ? new Date(mod.last_warning_at).toLocaleString('zh-CN') : '';
    box.hidden = false;
    box.innerHTML = `<strong>⚠️ 账号提示：累计收到 ${esc(mod.warning_count)} 次官方警告</strong>`
      + (mod.last_warning_note ? `<div class="muted" style="margin-top:4px">最近一次说明：${esc(mod.last_warning_note)}</div>` : '')
      + (when ? `<div class="muted" style="font-size:11px;margin-top:2px">最近警告时间：${esc(when)}</div>` : '');
  }

  function renderAlertToast() {
    const existing = $('official-notice-toast');
    const user = auth.getUser();
    if (!user || view.classList.contains('on')) {
      existing?.remove();
      return;
    }
    const urgent = items.find(item => !item.is_read && (item.kind === 'warning' || item.kind === 'ban' || item.kind === 'unban'));
    if (!urgent || urgent.id === dismissedAlertId) {
      existing?.remove();
      return;
    }
    const toast = existing || document.createElement('div');
    toast.id = 'official-notice-toast';
    toast.className = 'notif-toast';
    toast.innerHTML = `<div><strong>${esc(urgent.title)}</strong><div class="muted" style="margin-top:3px">${esc(urgent.body)}</div></div>`
      + `<div class="row" style="flex-shrink:0"><button type="button" class="btn" data-toast-open>查看通知</button><button type="button" class="btn ghost" data-toast-close>知道了</button></div>`;
    toast.querySelector('[data-toast-open]').onclick = () => {
      toast.remove();
      auth.openView('notifications');
    };
    toast.querySelector('[data-toast-close]').onclick = () => {
      dismissedAlertId = urgent.id;
      toast.remove();
    };
    if (!existing) document.body.appendChild(toast);
  }

  function renderList() {
    const list = $('notifications-list');
    const readAllBtn = $('notifications-read-all');
    if (readAllBtn) readAllBtn.disabled = unreadCount === 0;
    renderWarningSummary();
    if (!auth.getUser()) {
      list.innerHTML = '<div class="card muted">登录后可查看官方通知、警告记录与举报处理反馈。</div>';
      return;
    }
    const visible = filterMode === 'unread' ? items.filter(item => !item.is_read) : items;
    if (!visible.length) {
      list.innerHTML = `<div class="card muted">${filterMode === 'unread' ? '当前没有未读通知。' : '暂无官方通知。'}</div>`;
      return;
    }
    list.innerHTML = visible.map(item => {
      const meta = KIND_META[item.kind] || KIND_META.system;
      const when = item.created_at ? new Date(item.created_at).toLocaleString('zh-CN') : '';
      return `<article class="card notif-card${item.is_read ? '' : ' notif-unread'}" data-notif-id="${item.id}">
        <div class="row" style="justify-content:space-between;align-items:flex-start">
          <div>
            <span class="notif-badge ${meta.cls}">${esc(meta.label)}</span>
            ${item.is_read ? '' : '<span class="notif-badge unread">未读</span>'}
            <strong style="margin-left:6px">${esc(item.title)}</strong>
          </div>
          <span class="muted" style="font-size:11.5px">${esc(when)}</span>
        </div>
        <div style="margin-top:8px;white-space:pre-wrap;line-height:1.6">${esc(item.body)}</div>
        ${item.is_read ? '' : `<div class="row" style="margin-top:10px"><button type="button" class="btn ghost" data-notif-read="${item.id}">标为已读</button></div>`}
      </article>`;
    }).join('');
  }

  async function loadNotifications() {
    if (!auth.getUser()) {
      items = [];
      unreadCount = 0;
      updateNavBadge();
      renderList();
      renderAlertToast();
      return;
    }
    if (loading) return;
    loading = true;
    try {
      const {data} = await auth.authJson('/api/notifications?limit=50');
      items = data.items || [];
      unreadCount = Number(data.unread_count || 0);
      updateNavBadge();
      renderList();
      renderAlertToast();
    } catch (error) {
      if (view.classList.contains('on')) {
        $('notifications-list').innerHTML = `<div class="card err">官方通知读取失败：${esc(error.message)}</div>`;
      }
    } finally {
      loading = false;
    }
  }

  async function markRead(id) {
    try {
      const {data} = await auth.authJson(`/api/notifications/${id}/read`, {method: 'POST'});
      const match = items.find(item => Number(item.id) === Number(id));
      if (match) match.is_read = true;
      unreadCount = Number(data.unread_count ?? items.filter(item => !item.is_read).length);
      updateNavBadge();
      renderList();
      renderAlertToast();
    } catch (error) {
      window.alert(error.message);
    }
  }

  async function markAllRead() {
    try {
      await auth.authJson('/api/notifications/read-all', {method: 'POST'});
      items.forEach(item => { item.is_read = true; });
      unreadCount = 0;
      updateNavBadge();
      renderList();
      renderAlertToast();
    } catch (error) {
      window.alert(error.message);
    }
  }

  document.querySelectorAll('[data-notif-filter]').forEach(btn => btn.addEventListener('click', () => {
    filterMode = btn.dataset.notifFilter;
    document.querySelectorAll('[data-notif-filter]').forEach(item => {
      const active = item === btn;
      item.setAttribute('aria-pressed', String(active));
      item.classList.toggle('ghost', !active);
    });
    renderList();
  }));

  $('notifications-read-all')?.addEventListener('click', markAllRead);
  $('notifications-refresh')?.addEventListener('click', loadNotifications);
  $('notifications-list')?.addEventListener('click', event => {
    const readBtn = event.target.closest('[data-notif-read]');
    if (readBtn) markRead(Number(readBtn.dataset.notifRead));
  });

  document.querySelector('nav [data-view="notifications"]')?.addEventListener('click', () => {
    $('official-notice-toast')?.remove();
    loadNotifications();
  });

  window.addEventListener('pmg:auth-changed', () => {
    dismissedAlertId = 0;
    clearInterval(pollTimer);
    pollTimer = null;
    loadNotifications();
    if (auth.getUser()) {
      pollTimer = setInterval(() => {
        if (!document.hidden && auth.getUser()) loadNotifications();
      }, 15000);
    }
  });

  if (auth.getUser()) {
    loadNotifications();
    pollTimer = setInterval(() => {
      if (!document.hidden && auth.getUser()) loadNotifications();
    }, 15000);
  } else {
    renderList();
  }
})();
