/* Friend discovery, mutual-consent requests, and friend-only private messages. */
'use strict';

(() => {
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const auth = window.PMG_AUTH;
  if (!auth || !$('v-social')) return;

  let selectedFriend = null;
  const friendById = new Map();
  let lastMessageId = 0;
  let messageRequestVersion = 0;
  let messagePollBusy = false;
  let summaryPollBusy = false;
  let summaryTimer = null;
  let messageTimer = null;
  let reportingMessageId = null;

  const request = (path, options = {}) => auth.authJson(path, options);
  const isSocialView = () => $('v-social').classList.contains('on');

  function setStatus(text, error = false) {
    const el = $('social-status');
    el.textContent = text;
    el.className = error ? 'err' : 'muted';
  }

  function userLabel(user) {
    const steam = user.steam_id ? ` · SteamID ${esc(user.steam_id)}` : '';
    return `${esc(user.nickname || user.username)} <span class="muted">@${esc(user.username)} · ID ${user.id}${steam}</span>`;
  }

  function userRow(user, actionHtml) {
    return `<div class="social-user"><div>${userLabel(user)}</div><div class="row">${actionHtml}</div></div>`;
  }

  async function loadSummary() {
    if (summaryPollBusy) return;
    summaryPollBusy = true;
    try {
      const {data} = await request('/api/social/summary');
      friendById.clear();
      data.friends.forEach(user => friendById.set(Number(user.id), user));
      $('social-incoming-count').textContent = data.incoming.length ? `· ${data.incoming.length} 条待处理` : '';
      $('social-incoming').innerHTML = data.incoming.length
        ? data.incoming.map(user => userRow(user, `<button type="button" class="btn" data-friend-accept="${user.id}">通过</button><button type="button" class="btn ghost" data-friend-decline="${user.id}">拒绝</button>`)).join('')
        : '<div class="muted">暂无待处理申请。</div>';
      $('social-outgoing').textContent = data.outgoing.length
        ? `等待对方通过：${data.outgoing.map(u => `${u.nickname || u.username} (@${u.username})`).join('、')}`
        : '暂无发出的待处理申请。';
      $('social-friends').innerHTML = data.friends.length
        ? data.friends.map(user => userRow(user, `<button type="button" class="btn ghost" data-chat-open="${user.id}">${selectedFriend?.id === user.id ? '正在聊天' : '发消息'}${user.unread_count ? ` · ${user.unread_count} 条未读` : ''}</button>`)).join('')
        : '<div class="muted">还没有好友。搜索用户或从社区帖子发出好友申请吧。</div>';
      const totalUnread = data.friends.reduce((sum, user) => sum + user.unread_count, 0);
      const nav = document.querySelector('nav [data-view="social"]');
      if (nav) nav.textContent = totalUnread ? `💬 好友聊天 · ${totalUnread}` : '💬 好友聊天';
      window.dispatchEvent(new CustomEvent('pmg:nav-updated'));
    } catch (error) {
      $('social-incoming').innerHTML = `<div class="err">好友申请读取失败：${esc(error.message)}</div>`;
      $('social-friends').innerHTML = '';
    } finally {
      summaryPollBusy = false;
    }
  }

  async function searchUsers(query) {
    const results = $('social-search-results');
    results.innerHTML = '<div class="muted">正在查找…</div>';
    try {
      const {data} = await request(`/api/social/users?q=${encodeURIComponent(query)}`);
      data.items.forEach(user => friendById.set(Number(user.id), user));
      results.innerHTML = data.items.length ? data.items.map(user => {
        let action;
        if (user.relationship === 'friend') action = `<button type="button" class="btn ghost" data-chat-open="${user.id}">打开聊天</button>`;
        else if (user.relationship === 'outgoing') action = '<span class="muted">等待对方通过</span>';
        else if (user.relationship === 'incoming') action = '<button type="button" class="btn ghost" data-goto-inbox>查看待处理申请</button>';
        else action = `<button type="button" class="btn" data-friend-add="${user.id}">添加好友</button>`;
        return userRow(user, action);
      }).join('') : '<div class="muted">没有找到匹配的注册用户。</div>';
    } catch (error) {
      results.innerHTML = `<div class="err">搜索失败：${esc(error.message)}</div>`;
    }
  }

  function renderMessage(message) {
    const box = $('social-messages');
    if (box.querySelector(`[data-message-id="${CSS.escape(String(message.id))}"]`)) return;
    const mine = Number(message.sender_id) === Number(auth.getUser()?.id);
    const report = mine ? '' : `<button type="button" class="message-report" data-message-report="${message.id}">举报</button>`;
    const html = `<div class="social-message${mine ? ' mine' : ''}" data-message-id="${message.id}">${esc(message.body)}<time>${esc(new Date(message.created_at).toLocaleString('zh-CN'))}</time>${report}</div>`;
    if (!box.querySelector('.social-message')) box.innerHTML = '';
    box.insertAdjacentHTML('beforeend', html);
    lastMessageId = Math.max(lastMessageId, Number(message.id) || 0);
  }

  function openReportDialog(messageId) {
    reportingMessageId = Number(messageId);
    const dialog = $('social-report-dialog');
    $('social-report-reason').value = 'harassment';
    $('social-report-details').value = '';
    $('social-report-status').textContent = '';
    $('social-report-status').classList.remove('err');
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
  }

  async function submitMessageReport(event) {
    event.preventDefault();
    if (!reportingMessageId) return;
    const submit = event.target.querySelector('button[type="submit"]');
    submit.disabled = true;
    $('social-report-status').textContent = '正在提交…';
    try {
      await request('/api/social/messages/' + reportingMessageId + '/report', {
        method: 'POST',
        body: JSON.stringify({reason: $('social-report-reason').value, details: $('social-report-details').value.trim()}),
      });
      $('social-report-dialog').close();
      setStatus('举报已提交，等待管理员审核。');
    } catch (error) {
      $('social-report-status').textContent = error.message;
      $('social-report-status').classList.add('err');
    } finally {
      submit.disabled = false;
    }
  }

  async function loadMessages(initial = false) {
    if (!selectedFriend || messagePollBusy) return;
    messagePollBusy = true;
    const selectedId = Number(selectedFriend.id);
    const requestVersion = messageRequestVersion;
    try {
      const afterId = initial ? 0 : lastMessageId;
      const {data} = await request(`/api/social/friends/${selectedId}/messages?after_id=${afterId}&limit=50`);
      if (requestVersion !== messageRequestVersion || Number(selectedFriend?.id) !== selectedId) return;
      if (initial) {
        $('social-messages').innerHTML = '';
        lastMessageId = 0;
        if (!data.items.length) $('social-messages').innerHTML = '<div class="muted">还没有消息，打个招呼吧。</div>';
      }
      for (const message of data.items) renderMessage(message);
      if (data.items.length) $('social-messages').scrollTop = $('social-messages').scrollHeight;
      if (data.items.length || initial) loadSummary();
    } catch (error) {
      if (initial) $('social-messages').innerHTML = `<div class="err">聊天记录读取失败：${esc(error.message)}</div>`;
    } finally {
      messagePollBusy = false;
      if (requestVersion !== messageRequestVersion && selectedFriend) loadMessages(true);
    }
  }

  function openChat(friend) {
    selectedFriend = friend;
    messageRequestVersion += 1;
    lastMessageId = 0;
    $('social-chat-title').textContent = `与 ${friend.nickname || friend.username} 聊天`;
    $('social-message-input').disabled = false;
    $('social-message-input').placeholder = '输入消息…';
    $('social-message-send').disabled = false;
    $('social-messages').innerHTML = '<div class="muted">正在读取聊天记录…</div>';
    setStatus('好友聊天记录只对双方账号开放。');
    loadMessages(true);
  }

  async function respond(userId, action) {
    try {
      const {data} = await request(`/api/social/friend-requests/${userId}`, {
        method: 'PUT', body: JSON.stringify({action}),
      });
      setStatus(data.message);
      await loadSummary();
      if (action === 'accept') {
        const match = friendById.get(Number(userId));
        if (match) openChat(match);
      }
    } catch (error) {
      setStatus(error.message, true);
    }
  }

  async function addFriend(userId, sourceButton = null) {
    try {
      const {data} = await request('/api/social/friend-requests', {
        method: 'POST', body: JSON.stringify({user_id: Number(userId)}),
      });
      setStatus(data.message);
      await loadSummary();
      if (sourceButton) {
        sourceButton.textContent = data.relationship === 'friend' ? '已是好友' : data.relationship === 'incoming' ? '对方已申请' : '申请已发送';
        sourceButton.disabled = data.relationship !== 'incoming';
      }
      if (data.relationship === 'incoming') auth.openView('social');
    } catch (error) {
      setStatus(error.message, true);
      if (sourceButton) sourceButton.textContent = error.message;
    }
  }

  $('social-search-form').addEventListener('submit', event => {
    event.preventDefault();
    const query = $('social-search-input').value.trim();
    if (query) searchUsers(query);
  });

  $('social-report-form').addEventListener('submit', submitMessageReport);
  $('social-report-cancel').addEventListener('click', () => $('social-report-dialog').close());

  document.querySelector('nav [data-view="social"]')?.addEventListener('click', () => {
    loadSummary();
    clearInterval(summaryTimer);
    summaryTimer = setInterval(() => { if (isSocialView()) loadSummary(); }, 10000);
  });

  $('social-incoming').addEventListener('click', event => {
    const accept = event.target.closest('[data-friend-accept]');
    const decline = event.target.closest('[data-friend-decline]');
    if (accept) respond(accept.dataset.friendAccept, 'accept');
    if (decline) respond(decline.dataset.friendDecline, 'decline');
  });

  document.addEventListener('click', event => {
    const add = event.target.closest('[data-friend-add]');
    const open = event.target.closest('[data-chat-open]');
    const gotoInbox = event.target.closest('[data-goto-inbox]');
    const report = event.target.closest('[data-message-report]');
    if (report) openReportDialog(Number(report.dataset.messageReport));
    if (add) addFriend(add.dataset.friendAdd, add);
    if (open) {
      const id = Number(open.dataset.chatOpen);
      const user = friendById.get(id);
      if (user) openChat(user);
      else request(`/api/social/users?q=${encodeURIComponent(String(id))}`).then(({data}) => {
        const match = data.items.find(item => Number(item.id) === id);
        if (match) openChat(match);
      }).catch(error => setStatus(error.message, true));
    }
    if (gotoInbox) $('social-incoming').scrollIntoView({behavior: 'smooth', block: 'center'});
  });

  $('social-message-form').addEventListener('submit', async event => {
    event.preventDefault();
    if (!selectedFriend) return;
    const input = $('social-message-input');
    const body = input.value.trim();
    if (!body) return;
    $('social-message-send').disabled = true;
    try {
      const {data} = await request(`/api/social/friends/${selectedFriend.id}/messages`, {
        method: 'POST', body: JSON.stringify({body}),
      });
      if ($('social-messages').querySelector('.muted')) $('social-messages').innerHTML = '';
      renderMessage(data);
      $('social-messages').scrollTop = $('social-messages').scrollHeight;
      input.value = '';
      setStatus('消息已发送。');
    } catch (error) {
      setStatus(error.message, true);
    } finally {
      $('social-message-send').disabled = !selectedFriend;
      input.focus();
    }
  });

  function resetSocialState() {
    selectedFriend = null;
    friendById.clear();
    lastMessageId = 0;
    messageRequestVersion += 1;
    clearInterval(summaryTimer);
    summaryTimer = null;
    $('social-search-results').innerHTML = '';
    $('social-incoming-count').textContent = '';
    $('social-incoming').innerHTML = '<div class="muted">登录后查看好友申请。</div>';
    $('social-outgoing').textContent = '';
    $('social-friends').innerHTML = '<div class="muted">登录后查看好友列表。</div>';
    $('social-chat-title').textContent = '选择好友开始聊天';
    $('social-messages').innerHTML = '<div class="muted">聊天内容仅对你和好友可见。</div>';
    $('social-message-input').value = '';
    $('social-message-input').disabled = true;
    $('social-message-input').placeholder = '先从左侧选择一位好友…';
    $('social-message-send').disabled = true;
    setStatus('');
    const nav = document.querySelector('nav [data-view="social"]');
    if (nav) nav.textContent = '💬 好友聊天';
  }

  window.addEventListener('pmg:auth-changed', () => {
    resetSocialState();
    if (auth.getUser() && isSocialView()) {
      loadSummary();
      summaryTimer = setInterval(() => { if (isSocialView()) loadSummary(); }, 10000);
    }
  });

  messageTimer = setInterval(() => {
    if (isSocialView() && selectedFriend && !document.hidden) loadMessages();
  }, 2500);
  void messageTimer;
})();
