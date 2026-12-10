/**
 * rooms.js — 公开组队大厅、免审核入队、全队选游、AI 组队参谋、实时候选投票与过半满意锁定
 */
'use strict';

(() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  let currentRoomId = null;
  let currentSnapshot = null;
  let lastMessageId = 0;
  let lastHeadSig = '';
  let lastLockSig = '';
  let lastCandSig = '';
  let lastMsgSig = '';
  let meetupEditing = false;
  let pollTimer = null;
  let roomEventSource = null;
  let roomSocket = null;
  let rtConnectedLabel = '';
  let inviteTimer = null;

  function userLink(userId, label) {
    if (!userId) return `<strong>${esc(label)}</strong>`;
    return `<button type="button" class="user-link-btn" data-user-profile="${esc(userId)}">${esc(label)}</button>`;
  }

  const STATUS_TEXT = {
    recruiting: '招募中',
    voting: '选游投票中',
    locked: '已锁定成队',
    closed: '已关闭',
  };

  function disconnectRealtime() {
    if (roomEventSource) {
      roomEventSource.close();
      roomEventSource = null;
    }
    if (roomSocket) {
      roomSocket.close();
      roomSocket = null;
    }
    rtConnectedLabel = '';
  }

  function stopPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    disconnectRealtime();
  }

  function updateRealtimeBadge(label, active) {
    rtConnectedLabel = label;
    const el = $('room-rt-status');
    if (!el) return;
    el.innerHTML = `<span class="rt-dot ${active ? 'on' : ''}"></span><span>${esc(label)}</span>`;
  }

  function connectRealtime(roomId, realtimeCaps) {
    disconnectRealtime();
    const token = window.PMG_AUTH.getToken();
    const qs = token ? `?token=${encodeURIComponent(token)}` : '';

    if (realtimeCaps && realtimeCaps.websocket) {
      const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
      const ws = new WebSocket(`${proto}//${location.host}/api/rooms/${roomId}/ws${qs}`);
      roomSocket = ws;
      ws.onopen = () => updateRealtimeBadge('实时同步已连接 (WebSocket)', true);
      ws.onmessage = evt => {
        try {
          const msg = JSON.parse(evt.data);
          if (msg.type === 'room_updated' && currentRoomId === roomId) {
            refreshRoomDetail(true);
          }
        } catch {}
      };
      ws.onclose = () => {
        if (roomSocket === ws) updateRealtimeBadge('实时重连中…', false);
      };
      return;
    }

    if (typeof EventSource !== 'undefined') {
      const es = new EventSource(`/api/rooms/${roomId}/events${qs}`);
      roomEventSource = es;
      es.addEventListener('connected', () => updateRealtimeBadge('实时同步已连接 (SSE)', true));
      es.addEventListener('room_updated', () => {
        if (currentRoomId === roomId) refreshRoomDetail(true);
      });
      es.onerror = () => {
        if (roomEventSource === es) updateRealtimeBadge('实时重连中…', false);
      };
    }
  }

  function startPolling(realtimeCaps = null) {
    stopPolling();
    if (currentRoomId) connectRealtime(currentRoomId, realtimeCaps);
    pollTimer = setInterval(() => {
      if (!currentRoomId) return;
      const view = $('v-rooms');
      if (!view || !view.classList.contains('on')) return;
      refreshRoomDetail(true);
    }, 15000);
  }

  function setLobbyInviteBadge(count) {
    const navBtn = document.querySelector('nav button[data-view="rooms"]');
    if (!navBtn) return;
    navBtn.textContent = count > 0 ? `🎮 组队大厅 (${count})` : '🎮 组队大厅';
  }

  async function loadInvites() {
    const box = $('rooms-invites-box');
    const me = window.PMG_AUTH.getUser();
    if (!me) {
      setLobbyInviteBadge(0);
      if (box) { box.hidden = true; box.innerHTML = ''; }
      return;
    }
    try {
      const j = await window.PMG_AUTH.authJson('/api/invites?status=pending');
      const items = j.data.items || [];
      setLobbyInviteBadge(j.data.pending_count ?? items.length);
      if (!box) return;
      if (!items.length) {
        box.hidden = true;
        box.innerHTML = '';
        return;
      }
      box.hidden = false;
      box.innerHTML = `
        <div class="row" style="justify-content:space-between">
          <strong style="font-size:13.5px">📩 收到 ${items.length} 条站内组队邀请</strong>
          <span class="muted" style="font-size:11.5px">接受后将直接加入对应房间</span>
        </div>
        ${items.map(inv => `
          <div class="invite-item">
            <div>
              <div>
                ${userLink(inv.inviter_id, inv.inviter_nickname || inv.inviter_username)}
                邀请你加入 <strong>「${esc(inv.room_title)}」</strong>
                <span class="badge">${inv.room_member_count}/${inv.room_max_members} 人</span>
              </div>
              ${inv.message ? `<div class="muted" style="font-size:12px;margin-top:2px">附言：${esc(inv.message)}</div>` : ''}
            </div>
            <div class="row" style="gap:6px">
              <button type="button" class="btn" data-invite-respond="${inv.id}" data-accept="1" style="padding:5px 11px;font-size:12px">接受并进房</button>
              <button type="button" class="btn ghost" data-invite-respond="${inv.id}" data-accept="0" style="padding:5px 11px;font-size:12px">婉拒</button>
            </div>
          </div>
        `).join('')}
      `;
    } catch {
      // Ignore transient invite poll errors
    }
  }

  function formatPrice(g) {
    if (g.is_free || g.price_usd === 0) return '免费';
    if (typeof g.price_usd === 'number') return `$${g.price_usd.toFixed(2)}`;
    return '价格未知';
  }

  async function loadLobby() {
    stopPolling();
    currentRoomId = null;
    currentSnapshot = null;
    $('rooms-lobby-pane').hidden = false;
    $('rooms-detail-pane').hidden = true;
    loadInvites();

    const list = $('rooms-list');
    list.innerHTML = '<div class="loading">正在加载组队房间…</div>';
    const params = new URLSearchParams();
    const st = $('room-filter-status')?.value || '';
    const slot = $('room-filter-slot')?.value || '';
    const tag = $('room-filter-tag')?.value.trim() || '';
    const budget = $('room-filter-budget')?.value.trim() || '';
    const hasSpace = $('room-filter-space')?.checked;
    const mine = $('room-filter-mine')?.checked;
    if (st) params.set('status', st);
    if (slot) params.set('schedule_slot', slot);
    if (tag) params.set('tag', tag);
    if (budget) params.set('max_budget', budget);
    if (hasSpace) params.set('has_space', 'true');
    if (mine) params.set('mine', 'true');

    try {
      const j = await window.PMG_AUTH.authJson(`/api/rooms?${params}`);
      const items = j.data.items || [];
      if (!items.length) {
        list.innerHTML = '<div class="empty">当前筛选条件下暂无组队房间，点击右上角「创建公开房间」自己开一局吧！</div>';
        return;
      }
      const slotLabels = window.PMG_AUTH.SLOT_LABELS;
      list.innerHTML = items.map(r => `
        <div class="room-card">
          <div class="row" style="justify-content:space-between;align-items:start">
            <div>
              <strong style="font-size:15px">${esc(r.title)}</strong>
              <div class="muted" style="font-size:12px;margin-top:4px">
                房主：${userLink(r.owner_id, r.owner_nickname || r.owner_username)} ·
                时段：${esc(slotLabels[r.schedule_slot] || r.schedule_slot)} ·
                预算：${r.budget_usd != null ? `$${r.budget_usd} USD` : '不限'}
              </div>
            </div>
            <div class="row" style="gap:6px">
              <span class="badge ${r.status === 'locked' ? 'coop' : ''}">${esc(STATUS_TEXT[r.status] || r.status)}</span>
              <span class="badge">${r.member_count} / ${r.max_members} 人</span>
            </div>
          </div>
          ${r.description ? `<p class="muted" style="margin-top:8px;font-size:12.5px">${esc(r.description)}</p>` : ''}
          <div class="tags" style="margin-top:8px">
            <span class="badge coop">免审核公开</span>
            ${(r.target_tags || []).map(t => `<span class="tag">${esc(t)}</span>`).join('')}
            ${r.locked_game_name ? `<span class="badge coop">已定游戏：${esc(r.locked_game_name)}</span>` : ''}
          </div>
          <div class="row" style="margin-top:12px;justify-content:flex-end">
            <button type="button" class="btn ghost" data-enter-room="${r.id}">查看详情</button>
            ${r.status !== 'locked' && r.status !== 'closed' && r.member_count < r.max_members
              ? `<button type="button" class="btn" data-join-room="${r.id}">直接加入</button>`
              : ''}
          </div>
        </div>
      `).join('');

      list.querySelectorAll('[data-enter-room]').forEach(btn => {
        btn.onclick = () => openRoom(Number(btn.dataset.enterRoom));
      });
      list.querySelectorAll('[data-join-room]').forEach(btn => {
        btn.onclick = async () => {
          if (!window.PMG_AUTH.getUser()) {
            window.PMG_AUTH.showAuthGate('login');
            return;
          }
          try {
            await window.PMG_AUTH.authJson(`/api/rooms/${btn.dataset.joinRoom}/join`, { method: 'POST' });
            openRoom(Number(btn.dataset.joinRoom));
          } catch (err) {
            alert(err.message);
          }
        };
      });
    } catch (err) {
      list.innerHTML = `<div class="err">${esc(err.message)}</div>`;
    }
  }

  async function openRoom(roomId) {
    currentRoomId = roomId;
    currentSnapshot = null;
    lastMessageId = 0;
    lastHeadSig = '';
    lastLockSig = '';
    lastCandSig = '';
    lastMsgSig = '';
    meetupEditing = false;
    $('rooms-lobby-pane').hidden = true;
    $('rooms-detail-pane').hidden = false;
    $('room-rec-out').innerHTML = '';
    $('room-mates-out').innerHTML = '';
    const snap = await refreshRoomDetail(false);
    startPolling(snap?.realtime || null);
  }

  function renderMeetupPanel(r, members, isMember) {
    if (r.status !== 'locked') return '';
    const m = r.meetup || {};
    const hasPlan = Boolean(m.connect_detail || m.voice_channel || m.scheduled_time || m.note || m.updated_at);
    return `
      <div class="meetup-panel">
        <div class="meetup-head">
          <div>
            <strong style="font-size:14px">🎮 开黑联机准备：加好友与约定联机方式</strong>
            <div class="muted" style="font-size:11.5px;margin-top:2px">点击队员名字可查看完整个人主页与游戏库，可直接复制 SteamID 加好友。</div>
          </div>
          ${isMember ? `<button type="button" class="btn ghost" id="room-meetup-toggle" style="padding:5px 11px;font-size:12px">${meetupEditing ? '收起编辑' : (hasPlan ? '修改联机约定' : '填写联机约定')}</button>` : ''}
        </div>

        <div class="meetup-friends">
          ${members.map(mem => `
            <div class="meetup-friend-card">
              <div style="min-width:0">
                <div>${userLink(mem.user_id, mem.nickname)} ${mem.role === 'owner' ? '<span class="badge coop">房主</span>' : ''}</div>
                <div class="muted" style="font-size:11.5px;margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">
                  ${mem.steam_id ? `SteamID: <code>${esc(mem.steam_id)}</code>` : '暂未绑定 SteamID'}
                </div>
              </div>
              ${mem.steam_id ? `
                <div class="row" style="gap:4px;flex-shrink:0">
                  <button type="button" class="btn ghost" data-copy-text="${esc(mem.steam_id)}" style="padding:4px 8px;font-size:11px">复制</button>
                  ${mem.steam_profile_url ? `<a class="btn ghost" href="${esc(mem.steam_profile_url)}" target="_blank" rel="noopener" style="padding:4px 8px;font-size:11px;text-decoration:none">Steam ↗</a>` : ''}
                </div>
              ` : ''}
            </div>
          `).join('')}
        </div>

        <div class="meetup-summary">
          ${hasPlan ? `
            <div><strong>联机方式：</strong>${esc(m.connect_label || 'Steam 好友邀请 / 直接拉人')} ${m.connect_detail ? `· <code>${esc(m.connect_detail)}</code> <button type="button" class="btn ghost" data-copy-text="${esc(m.connect_detail)}" style="padding:2px 7px;font-size:11px">复制凭证</button>` : ''}</div>
            ${m.voice_channel ? `<div><strong>语音频道：</strong>${esc(m.voice_channel)}</div>` : ''}
            ${m.scheduled_time ? `<div><strong>约定时间：</strong>${esc(m.scheduled_time)}</div>` : ''}
            ${m.note ? `<div><strong>补充说明：</strong>${esc(m.note)}</div>` : ''}
            ${m.updated_by ? `<div class="muted" style="font-size:11px;margin-top:3px">由 ${esc(m.updated_by)} 更新${m.updated_at ? ` (${esc(m.updated_at.slice(0, 16).replace('T', ' '))})` : ''}</div>` : ''}
          ` : '<span class="muted">暂未填写联机约定，点击右上角「填写联机约定」告知队友房间号、语音频道与开黑时间。</span>'}
        </div>

        ${isMember && meetupEditing ? `
          <form id="room-meetup-form" style="margin-top:10px;padding-top:10px;border-top:1px solid var(--line)">
            <div class="meetup-form-grid">
              <div class="auth-field" style="margin-bottom:0">
                <label>联机方式</label>
                <select name="connect_mode">
                  <option value="steam_invite" ${m.connect_mode === 'steam_invite' ? 'selected' : ''}>Steam 好友邀请 / 直接拉人</option>
                  <option value="lobby_code" ${m.connect_mode === 'lobby_code' ? 'selected' : ''}>游戏内房间号 / 邀请码</option>
                  <option value="dedicated_server" ${m.connect_mode === 'dedicated_server' ? 'selected' : ''}>自建服务器 IP:端口 / 密码</option>
                  <option value="lan_or_p2p" ${m.connect_mode === 'lan_or_p2p' ? 'selected' : ''}>局域网 / 加速器直连</option>
                </select>
              </div>
              <div class="auth-field" style="margin-bottom:0">
                <label>房间号 / 服务器地址 / 密码</label>
                <input name="connect_detail" value="${esc(m.connect_detail || '')}" maxlength="160" placeholder="例如：房间码 8392 / 密码 1234">
              </div>
              <div class="auth-field" style="margin-bottom:0">
                <label>语音频道</label>
                <input name="voice_channel" value="${esc(m.voice_channel || '')}" maxlength="120" placeholder="例如：KOOK 频道 #4510 / Steam 语音">
              </div>
              <div class="auth-field" style="margin-bottom:0">
                <label>约定开黑时间</label>
                <input name="scheduled_time" value="${esc(m.scheduled_time || '')}" maxlength="80" placeholder="例如：今晚 20:30">
              </div>
            </div>
            <div class="auth-field" style="margin-top:8px;margin-bottom:0">
              <label>补充说明（可选：谁建房、模组清单等）</label>
              <input name="note" value="${esc(m.note || '')}" maxlength="240" placeholder="例如：我来开主机，大家加我 Steam 好友直接进">
            </div>
            <div class="row" style="justify-content:flex-end;margin-top:10px">
              <button type="button" class="btn ghost" id="room-meetup-cancel">取消</button>
              <button type="submit" class="btn">保存并通知全队</button>
            </div>
          </form>
        ` : ''}
      </div>
    `;
  }

  function renderRoomDetail(snapshot) {
    currentSnapshot = snapshot;
    const r = snapshot.room;
    const members = snapshot.members || [];
    const me = window.PMG_AUTH.getUser();
    const isMember = Boolean(me && members.some(m => m.user_id === me.id));
    const isOwner = Boolean(me && r.owner_id === me.id);
    const slotLabels = window.PMG_AUTH.SLOT_LABELS;

    const headSig = JSON.stringify({
      id: r.id,
      status: r.status,
      owner_id: r.owner_id,
      mc: r.member_count,
      mm: r.max_members,
      lg: r.locked_game?.appid || null,
      meetup: r.meetup || null,
      members: members.map(m => [m.user_id, m.steam_id || '']),
      isMember,
      isOwner,
      uid: me?.id || null,
      meetupEditing,
    });
    const skipHead = meetupEditing && Boolean($('room-meetup-form'));
    if (!skipHead && headSig !== lastHeadSig) {
      lastHeadSig = headSig;
      $('room-detail-head').innerHTML = `
        <div class="row" style="justify-content:space-between;align-items:center;flex-wrap:wrap">
          <div class="row">
            <button type="button" class="btn ghost" id="room-back-btn">← 返回大厅</button>
            <div>
              <div class="row" style="gap:8px;align-items:center;flex-wrap:wrap">
                <h2 style="margin:0">${esc(r.title)}</h2>
                <span id="room-rt-status" class="rt-status">
                  <span class="rt-dot ${rtConnectedLabel.includes('已连接') ? 'on' : ''}"></span>
                  <span>${esc(rtConnectedLabel || '连接实时通道…')}</span>
                </span>
              </div>
              <div class="muted" style="font-size:12px">
                ${esc(STATUS_TEXT[r.status] || r.status)} · ${r.member_count}/${r.max_members} 人 ·
                时段 ${esc(slotLabels[r.schedule_slot] || r.schedule_slot)} ·
                预算 ${r.budget_usd != null ? `$${r.budget_usd} USD` : '不限'} · 免审核公开房
              </div>
            </div>
          </div>
          <div class="row">
            ${!isMember && r.status !== 'locked' && r.status !== 'closed' && r.member_count < r.max_members
              ? '<button type="button" class="btn" id="room-join-now">免审核加入房间</button>'
              : ''}
            ${isOwner && r.status === 'locked'
              ? '<button type="button" class="btn ghost" id="room-unlock-btn">🔓 解锁重选游戏</button>'
              : ''}
            ${isOwner && r.status !== 'closed'
              ? '<button type="button" class="btn ghost danger" id="room-close-btn">关闭房间</button>'
              : ''}
            ${isMember && r.status !== 'closed' ? '<button type="button" class="btn ghost" id="room-leave-now">退出房间</button>' : ''}
          </div>
        </div>
        ${r.status === 'closed'
          ? '<div class="closed-banner">此房间已关闭，当前仅可浏览历史消息与选游记录。</div>'
          : ''}
        ${r.status === 'locked' && r.locked_game
          ? `<div class="locked-banner">🎉 本队已过半满意通过，成功锁定成队游戏：<strong>《${esc(r.locked_game.name)}》</strong>（${formatPrice(r.locked_game)}）！</div>`
          : ''}
        ${renderMeetupPanel(r, members, isMember && r.status !== 'closed')}
      `;

      $('room-back-btn').onclick = loadLobby;
      if ($('room-join-now')) {
        $('room-join-now').onclick = async () => {
          if (!window.PMG_AUTH.getUser()) { window.PMG_AUTH.showAuthGate('login'); return; }
          try {
            await window.PMG_AUTH.authJson(`/api/rooms/${r.id}/join`, { method: 'POST' });
            await refreshRoomDetail(false);
          } catch (err) { alert(err.message); }
        };
      }
      if ($('room-unlock-btn')) {
        $('room-unlock-btn').onclick = async () => {
          if (!confirm('确定要解锁房间并允许重新选游锁定吗？')) return;
          try {
            const j = await window.PMG_AUTH.authJson(`/api/rooms/${r.id}/unlock`, { method: 'POST' });
            lastHeadSig = '';
            lastCandSig = '';
            lastMsgSig = '';
            renderRoomDetail(j.data);
          } catch (err) { alert(err.message); }
        };
      }
      if ($('room-close-btn')) {
        $('room-close-btn').onclick = async () => {
          if (!confirm('确定要关闭该组队房间吗？关闭后无法继续投票或聊天。')) return;
          try {
            const j = await window.PMG_AUTH.authJson(`/api/rooms/${r.id}/close`, { method: 'POST' });
            lastHeadSig = '';
            lastLockSig = '';
            lastCandSig = '';
            lastMsgSig = '';
            renderRoomDetail(j.data);
          } catch (err) { alert(err.message); }
        };
      }
      if ($('room-leave-now')) {
        $('room-leave-now').onclick = async () => {
          try {
            await window.PMG_AUTH.authJson(`/api/rooms/${r.id}/leave`, { method: 'POST' });
            loadLobby();
          } catch (err) { alert(err.message); }
        };
      }
      if ($('room-meetup-toggle')) {
        $('room-meetup-toggle').onclick = () => {
          meetupEditing = !meetupEditing;
          lastHeadSig = '';
          renderRoomDetail(snapshot);
        };
      }
      if ($('room-meetup-cancel')) {
        $('room-meetup-cancel').onclick = () => {
          meetupEditing = false;
          lastHeadSig = '';
          renderRoomDetail(snapshot);
        };
      }
      if ($('room-meetup-form')) {
        $('room-meetup-form').onsubmit = async e => {
          e.preventDefault();
          const f = e.target;
          try {
            const j = await window.PMG_AUTH.authJson(`/api/rooms/${r.id}/meetup`, {
              method: 'PUT',
              body: JSON.stringify({
                connect_mode: f.connect_mode.value,
                connect_detail: f.connect_detail.value.trim(),
                voice_channel: f.voice_channel.value.trim(),
                scheduled_time: f.scheduled_time.value.trim(),
                note: f.note.value.trim(),
              }),
            });
            meetupEditing = false;
            lastHeadSig = '';
            lastMsgSig = '';
            renderRoomDetail(j.data);
          } catch (err) { alert(err.message); }
        };
      }
    }

    // 1. 左栏成员列表
    $('room-members-list').innerHTML = members.map(m => `
      <div class="room-member-row">
        <div class="row" style="justify-content:space-between;align-items:center">
          <div>
            ${userLink(m.user_id, m.nickname)}
            ${m.role === 'owner' ? '<span class="badge coop">房主</span>' : ''}
            ${m.is_demo ? '<span class="badge">演示队友</span>' : ''}
          </div>
          <div class="row" style="gap:4px">
            ${m.steam_id ? `<button type="button" class="btn ghost" data-copy-text="${esc(m.steam_id)}" style="padding:2px 7px;font-size:11px" title="复制 SteamID：${esc(m.steam_id)}">复制 SteamID</button>` : ''}
            ${isOwner && r.status !== 'closed' && m.user_id !== me?.id
              ? `<button type="button" class="btn ghost danger" data-kick-user="${m.user_id}" data-kick-name="${esc(m.nickname)}" style="padding:2px 7px;font-size:11px">移出</button>`
              : ''}
          </div>
        </div>
        <div class="muted" style="font-size:11.5px;margin-top:3px">
          ${m.has_library ? `库 ${m.owned_count} 款` : '无库（纯标签参选）'}
          ${m.liked_tags?.length ? ` · ${esc(m.liked_tags.slice(0, 3).join('/'))}` : ''}
        </div>
        ${m.steam_id ? `<div class="muted" style="font-size:11px;margin-top:2px">SteamID: <code>${esc(m.steam_id)}</code></div>` : ''}
      </div>
    `).join('');

    const canInviteMore = isMember && r.status !== 'locked' && r.status !== 'closed' && r.member_count < r.max_members;
    if ($('room-invite-direct-row')) $('room-invite-direct-row').hidden = !canInviteMore;

    // 2. 中栏消息流
    renderRoomMessages(snapshot.messages || []);

    // 3. 右栏锁定确认与实时投票池
    renderLockProposal(snapshot.lock_proposal, r, members, isMember);
    renderCandidates(snapshot.candidates || [], r, isMember);

    // 控件权限状态
    const canOperate = isMember && r.status !== 'locked' && r.status !== 'closed';
    if ($('room-chat-send')) $('room-chat-send').disabled = !isMember || r.status === 'closed';
    if ($('room-ai-advise-btn')) $('room-ai-advise-btn').disabled = !isMember || r.status === 'closed';
    if ($('room-rec-btn')) $('room-rec-btn').disabled = !isMember || r.status === 'closed';
    if ($('room-add-cand-btn')) $('room-add-cand-btn').disabled = !canOperate;
  }

  function renderRoomMessages(messages) {
    const box = $('room-messages');
    if (!box) return;
    const sig = `${messages.length}:${messages.length ? messages[messages.length - 1].id : 0}`;
    if (sig === lastMsgSig && box.children.length) return;
    lastMsgSig = sig;
    box.innerHTML = messages.map(m => {
      if (m.msg_type === 'system') {
        return `<div class="room-sys-msg">${esc(m.content)}</div>`;
      }
      if (m.msg_type === 'ai_proposal') {
        const meta = m.metadata || {};
        const proposals = meta.proposals || [];
        return `
          <div class="room-ai-card">
            <div class="row" style="justify-content:space-between;margin-bottom:6px">
              <strong style="color:var(--acc2)">🤖 AI 组队参谋（由 ${esc(meta.asked_by || '成员')} 呼叫）</strong>
              <span class="badge">${esc(meta.model || 'playmate-rag-local')}</span>
            </div>
            ${meta.prompt ? `<div class="muted" style="font-size:12px;margin-bottom:6px">附加需求：${esc(meta.prompt)}</div>` : ''}
            <div style="font-size:13px;line-height:1.7">${esc(m.content).replace(/\n/g, '<br>')}</div>
            ${proposals.length ? `
              <div class="ai-subblock" style="margin-top:10px;display:grid;gap:6px">
                ${proposals.map(p => `
                  <div class="ai-ev-item">
                    <div class="row" style="justify-content:space-between">
                      <strong>${esc(p.name)}（${formatPrice(p)}）</strong>
                      <button type="button" class="btn ghost room-push-cand" data-appid="${esc(p.appid)}" style="padding:3px 9px;font-size:11.5px">+ 加入投票</button>
                    </div>
                    <div class="muted" style="font-size:11.5px;margin-top:3px">
                      已有：${p.owned_members?.length ? esc(p.owned_members.join('、')) : '无'} ·
                      需购：${p.missing_members?.length ? esc(p.missing_members.join('、')) : '全员已有'}
                    </div>
                  </div>
                `).join('')}
              </div>
            ` : ''}
          </div>
        `;
      }
      return `
        <div class="room-chat-msg">
          ${userLink(m.sender_id, m.sender_nickname || '成员')}：
          <span>${esc(m.content)}</span>
        </div>
      `;
    }).join('') || '<div class="empty">暂无消息，发句话或呼叫 AI 组队参谋试试吧</div>';
    if (messages.length) {
      lastMessageId = messages[messages.length - 1].id;
      box.scrollTop = box.scrollHeight;
    }
  }

  function renderLockProposal(lp, room, members, isMember) {
    const box = $('room-lock-box');
    if (!box) return;
    const me = window.PMG_AUTH.getUser();
    const sig = JSON.stringify({ lp, status: room.status, uid: me?.id || null, isMember });
    if (sig === lastLockSig && box.innerHTML) return;
    lastLockSig = sig;

    if (!lp || room.status === 'locked') {
      box.innerHTML = '';
      return;
    }
    if (lp.status === 'rejected') {
      box.innerHTML = `<div class="lock-box warn">上一次《${esc(lp.game_name)}》锁定提案未获其余队员过半同意（反对 ${lp.disagree_count}/${lp.other_count}），可重新选定游戏发起锁定。</div>`;
      return;
    }
    if (lp.status === 'cancelled') {
      box.innerHTML = `<div class="lock-box">上一次《${esc(lp.game_name)}》锁定提案已取消。</div>`;
      return;
    }
    const isProposer = me && lp.proposer_id === me.id;
    const myResp = me ? (lp.responses || []).find(x => x.user_id === me.id) : null;
    const pendingNames = (lp.pending_voters || []).map(x => userLink(x.user_id, x.nickname)).join('、');
    box.innerHTML = `
      <div class="lock-box active">
        <div><strong>⏳ 锁定确认中：《${esc(lp.game_name)}》</strong></div>
        <div class="muted" style="font-size:12px;margin-top:4px">
          由 ${userLink(lp.proposer_id, lp.proposer_nickname)} 选定 · 其余 ${lp.other_count} 人需至少 <b>${lp.needed_agree}</b> 人满意
          （当前满意 <b>${lp.agree_count}</b> / 不满意 <b>${lp.disagree_count}</b>）
        </div>
        ${(lp.responses || []).length ? `
          <div class="muted" style="font-size:11.5px;margin-top:4px">
            已表态：${lp.responses.map(x => `${userLink(x.user_id, x.nickname)}(${x.is_demo ? '人机自动满意' : (x.agree ? '满意' : '不满意')})`).join('、')}
          </div>
        ` : ''}
        ${pendingNames ? `<div class="muted" style="font-size:11.5px;margin-top:3px">待表态：${pendingNames}</div>` : ''}
        <div class="row" style="margin-top:8px">
          ${isMember && !isProposer ? `
            <button type="button" class="btn" data-lp-action="agree" style="padding:6px 12px;font-size:12px">✅ 满意同意${myResp?.agree === true ? ' (已选)' : ''}</button>
            <button type="button" class="btn ghost" data-lp-action="disagree" style="padding:6px 12px;font-size:12px">❌ 不满意${myResp?.agree === false ? ' (已选)' : ''}</button>
          ` : ''}
          ${(isProposer || (me && room.owner_id === me.id)) ? `
            <button type="button" class="btn ghost" data-lp-action="cancel" style="padding:6px 10px;font-size:12px">取消锁定</button>
          ` : ''}
        </div>
        <div id="lp-feedback" class="err" style="font-size:12px;margin-top:6px" hidden></div>
      </div>
    `;
  }

  function renderCandidates(candidates, room, isMember) {
    const box = $('room-candidates');
    if (!box) return;
    const me = window.PMG_AUTH.getUser();
    const sig = JSON.stringify({ candidates, status: room.status, mc: room.member_count, uid: me?.id || null, isMember });
    if (sig === lastCandSig && box.innerHTML) return;
    lastCandSig = sig;

    if (!candidates.length) {
      box.innerHTML = '<div class="empty">暂无候选游戏，可从左侧全队推荐或 AI 提案加入</div>';
      return;
    }
    const canVote = isMember && room.status !== 'locked' && room.status !== 'closed';
    const canPropose = canVote && room.member_count >= 2;

    box.innerHTML = candidates.map(c => {
      const myVote = me ? (c.votes || []).find(v => v.user_id === me.id)?.score : 0;
      const ownedTxt = (c.member_ownership || [])
        .map(m => `<span class="badge ${m.owned ? 'coop' : ''}">${esc(m.nickname)}:${m.owned ? '已有' : '未有'}</span>`)
        .join(' ');
      const votersTxt = (c.votes || []).map(v => `${esc(v.nickname)}${v.score > 0 ? '👍' : '👎'}`).join(' ');
      return `
        <div class="cand-card">
          <div class="row" style="justify-content:space-between;align-items:start">
            <div>
              <strong>${esc(c.name)}</strong>
              <span class="badge" style="margin-left:4px">${formatPrice(c)}</span>
            </div>
            <span class="badge ${c.net_score > 0 ? 'coop' : ''}">净票 ${c.net_score >= 0 ? '+' : ''}${c.net_score}</span>
          </div>
          ${c.reason ? `<div class="muted" style="font-size:11.5px;margin-top:4px">${esc(c.reason)}</div>` : ''}
          <div class="tags" style="margin-top:6px">${ownedTxt}</div>
          <div class="muted" style="font-size:11.5px;margin-top:6px">
            赞成 ${c.upvotes} · 反对 ${c.downvotes}${votersTxt ? `（${votersTxt}）` : ''}
          </div>
          ${canVote ? `
            <div class="row" style="margin-top:8px;gap:6px">
              <button type="button" class="btn ${myVote === 1 ? '' : 'ghost'}" data-vote-app="${esc(c.appid)}" data-score="${myVote === 1 ? 0 : 1}" style="padding:4px 9px;font-size:11.5px">👍 ${myVote === 1 ? '已赞' : '赞成'}</button>
              <button type="button" class="btn ${myVote === -1 ? '' : 'ghost'}" data-vote-app="${esc(c.appid)}" data-score="${myVote === -1 ? 0 : -1}" style="padding:4px 9px;font-size:11.5px">👎 ${myVote === -1 ? '已踩' : '反对'}</button>
              ${canPropose ? `<button type="button" class="btn ghost" data-propose-lock="${esc(c.appid)}" style="padding:4px 9px;font-size:11.5px;margin-left:auto">🔒 选定并锁定</button>` : ''}
            </div>
          ` : ''}
        </div>
      `;
    }).join('');
  }

  function showLockFeedback(msg) {
    const fb = $('lp-feedback');
    if (fb) {
      fb.textContent = msg;
      fb.hidden = false;
    } else {
      alert(msg);
    }
  }

  async function respondLock(agree) {
    try {
      const j = await window.PMG_AUTH.authJson(`/api/rooms/${currentRoomId}/lock-proposal/respond`, {
        method: 'POST',
        body: JSON.stringify({ agree }),
      });
      lastLockSig = '';
      renderRoomDetail(j.data);
    } catch (err) { showLockFeedback(err.message); }
  }

  async function cancelLock() {
    try {
      const j = await window.PMG_AUTH.authJson(`/api/rooms/${currentRoomId}/lock-proposal`, { method: 'DELETE' });
      lastLockSig = '';
      renderRoomDetail(j.data);
    } catch (err) { showLockFeedback(err.message); }
  }

  async function refreshRoomDetail(silent = false) {
    if (!currentRoomId) return null;
    try {
      const j = await window.PMG_AUTH.authJson(`/api/rooms/${currentRoomId}`);
      renderRoomDetail(j.data);
      return j.data;
    } catch (err) {
      if (!silent) alert(err.message);
      return null;
    }
  }

  async function runRoomRecommend() {
    if (!currentRoomId) return;
    const out = $('room-rec-out');
    out.innerHTML = '<div class="loading">正在结合全队库与标签计算联机推荐…</div>';
    try {
      const j = await window.PMG_AUTH.authJson(`/api/rooms/${currentRoomId}/recommend`, {
        method: 'POST',
        body: JSON.stringify({
          strategy: $('room-rec-strategy').value,
          ownership: $('room-rec-ownership').value,
          topk: 6,
        }),
      });
      const items = j.data.items || [];
      if (!items.length) {
        out.innerHTML = `<div class="muted">${esc(j.data.notice || '暂无符合条件的游戏')}</div>`;
        return;
      }
      out.innerHTML = items.map(it => `
        <div class="cand-card" style="margin-top:8px">
          <div class="row" style="justify-content:space-between">
            <strong>${esc(it.name)}</strong>
            <span class="badge">${formatPrice(it)} · 分 ${it.score}</span>
          </div>
          <div class="muted" style="font-size:11.5px;margin-top:3px">${esc(it.reason)}</div>
          <div class="row" style="margin-top:6px;justify-content:space-between">
            <span class="muted" style="font-size:11.5px">已有 ${it.owner_count}/${it.members.length} 人</span>
            <button type="button" class="btn ghost room-push-cand" data-appid="${esc(it.appid)}" style="padding:3px 8px;font-size:11.5px">+ 加入投票</button>
          </div>
        </div>
      `).join('');
    } catch (err) {
      out.innerHTML = `<div class="err">${esc(err.message)}</div>`;
    }
  }

  async function sendRoomInvite(payload, triggerBtn = null) {
    if (!currentRoomId) return;
    if (triggerBtn) triggerBtn.disabled = true;
    try {
      const j = await window.PMG_AUTH.authJson(`/api/rooms/${currentRoomId}/invite`, {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      if (j.data.snapshot) {
        lastHeadSig = '';
        lastMsgSig = '';
        renderRoomDetail(j.data.snapshot);
      }
      if (triggerBtn) {
        triggerBtn.textContent = j.data.auto_accepted ? '已自动进房' : '已发送邀请';
      }
      return true;
    } catch (err) {
      if (triggerBtn) triggerBtn.disabled = false;
      alert(err.message);
      return false;
    }
  }

  async function findRoomMates() {
    if (!currentRoomId) return;
    const out = $('room-mates-out');
    out.innerHTML = '<div class="loading">匹配站内合适搭子…</div>';
    try {
      const j = await window.PMG_AUTH.authJson(`/api/rooms/${currentRoomId}/candidate-mates?topk=5`);
      const items = j.data.items || [];
      const me = window.PMG_AUTH.getUser();
      const r = currentSnapshot?.room;
      const members = currentSnapshot?.members || [];
      const canInvite = Boolean(
        me && r && r.status !== 'locked' && r.status !== 'closed'
        && r.member_count < r.max_members && members.some(m => m.user_id === me.id)
      );
      out.innerHTML = items.length ? items.map(m => `
        <div class="cand-card" style="margin-top:6px">
          <div class="row" style="justify-content:space-between">
            ${userLink(m.user_id, m.nickname)}
            <span class="badge coop">契合 ${(m.score * 100).toFixed(0)}%</span>
          </div>
          <div class="muted" style="font-size:11.5px;margin-top:3px">${esc(m.reason)}</div>
          ${canInvite ? `
            <div class="row" style="justify-content:flex-end;margin-top:6px">
              <button type="button" class="btn ghost" data-invite-user="${m.user_id}" style="padding:3px 9px;font-size:11.5px">📩 邀请入房</button>
            </div>
          ` : ''}
        </div>
      `).join('') : '<div class="muted">暂无匹配的站内在线玩家</div>';
    } catch (err) {
      out.innerHTML = `<div class="err">${esc(err.message)}</div>`;
    }
  }

  function openCreateWithDraft(draft = null) {
    window.PMG_AUTH.openView('rooms');
    const dlg = $('create-room-dialog');
    const form = $('create-room-form');
    if (!dlg || !form) return;
    form.reset();
    if (draft) {
      form.title.value = draft.title || '';
      form.max_members.value = String(draft.max_members || 3);
      form.budget_usd.value = draft.budget_usd != null ? String(draft.budget_usd) : '';
      form.schedule_slot.value = draft.schedule_slot || 'evening';
      form.target_tags.value = (draft.target_tags || []).join(', ');
      form.candidate_appids.value = (draft.candidates || []).map(c => c.appid).join(',');
    }
    dlg.showModal();
  }

  function initRooms() {
    $('rooms-refresh-btn')?.addEventListener('click', loadLobby);
    $('rooms-create-btn')?.addEventListener('click', () => {
      if (!window.PMG_AUTH.getUser()) { window.PMG_AUTH.showAuthGate('login'); return; }
      openCreateWithDraft(null);
    });
    $('create-room-cancel')?.addEventListener('click', () => $('create-room-dialog')?.close());

    $('create-room-form')?.addEventListener('submit', async e => {
      e.preventDefault();
      const f = e.target;
      const body = {
        title: f.title.value.trim(),
        max_members: Number(f.max_members.value),
        budget_usd: f.budget_usd.value.trim() === '' ? null : Number(f.budget_usd.value),
        schedule_slot: f.schedule_slot.value,
        target_tags: f.target_tags.value.split(/[,，]/).map(s => s.trim()).filter(Boolean),
        description: f.description.value.trim(),
        candidate_appids: f.candidate_appids.value.split(/[,，]/).map(s => s.trim()).filter(Boolean),
      };
      try {
        const j = await window.PMG_AUTH.authJson('/api/rooms', {
          method: 'POST',
          body: JSON.stringify(body),
        });
        $('create-room-dialog').close();
        openRoom(j.data.room.id);
      } catch (err) {
        alert(err.message);
      }
    });

    $('room-rec-btn')?.addEventListener('click', runRoomRecommend);
    $('room-mates-btn')?.addEventListener('click', findRoomMates);

    async function sendDirectInvite() {
      const input = $('room-invite-input');
      const account = input ? input.value.trim() : '';
      if (!account || !currentRoomId) return;
      const ok = await sendRoomInvite({ account });
      if (ok && input) input.value = '';
    }

    $('room-invite-send')?.addEventListener('click', sendDirectInvite);
    $('room-invite-input')?.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        sendDirectInvite();
      }
    });

    $('room-mates-out')?.addEventListener('click', e => {
      const btn = e.target.closest('[data-invite-user]');
      if (!btn || !currentRoomId) return;
      sendRoomInvite({ invitee_id: Number(btn.dataset.inviteUser) }, btn);
    });

    $('room-members-list')?.addEventListener('click', async e => {
      const btn = e.target.closest('[data-kick-user]');
      if (!btn || !currentRoomId) return;
      const name = btn.dataset.kickName || '该队员';
      if (!confirm(`确定要将「${name}」移出房间吗？`)) return;
      try {
        const j = await window.PMG_AUTH.authJson(`/api/rooms/${currentRoomId}/kick`, {
          method: 'POST',
          body: JSON.stringify({ user_id: Number(btn.dataset.kickUser) }),
        });
        lastHeadSig = '';
        lastLockSig = '';
        lastMsgSig = '';
        renderRoomDetail(j.data);
      } catch (err) { alert(err.message); }
    });

    $('rooms-invites-box')?.addEventListener('click', async e => {
      const btn = e.target.closest('[data-invite-respond]');
      if (!btn) return;
      const inviteId = Number(btn.dataset.inviteRespond);
      const accept = btn.dataset.accept === '1';
      btn.disabled = true;
      try {
        const j = await window.PMG_AUTH.authJson(`/api/invites/${inviteId}/respond`, {
          method: 'POST',
          body: JSON.stringify({ accept }),
        });
        await loadInvites();
        if (accept && j.data.snapshot?.room?.id) {
          openRoom(j.data.snapshot.room.id);
        }
      } catch (err) {
        btn.disabled = false;
        alert(err.message);
      }
    });

    async function sendRoomChat() {
      const input = $('room-chat-input');
      const text = input.value.trim();
      if (!text || !currentRoomId) return;
      input.value = '';
      try {
        await window.PMG_AUTH.authJson(`/api/rooms/${currentRoomId}/messages`, {
          method: 'POST',
          body: JSON.stringify({ content: text }),
        });
        await refreshRoomDetail(true);
      } catch (err) { alert(err.message); }
    }

    $('room-chat-send')?.addEventListener('click', sendRoomChat);
    $('room-chat-input')?.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        sendRoomChat();
      }
    });

    document.querySelectorAll('[data-room-ai-chip]').forEach(chip => {
      chip.addEventListener('click', () => {
        const box = $('room-ai-prompt');
        if (!box) return;
        const val = chip.dataset.roomAiChip;
        box.value = box.value.trim() ? `${box.value.trim()}，${val}` : val;
        box.focus();
      });
    });

    async function callRoomAiAdvise() {
      if (!currentRoomId) return;
      const input = $('room-ai-prompt') || $('room-chat-input');
      const prompt = input ? input.value.trim() : '';
      if (input) input.value = '';
      const btn = $('room-ai-advise-btn');
      btn.disabled = true;
      btn.textContent = 'AI 分析中…';
      try {
        const j = await window.PMG_AUTH.authJson(`/api/rooms/${currentRoomId}/ai-advise`, {
          method: 'POST',
          body: JSON.stringify({ prompt, auto_add_candidates: true }),
        });
        lastCandSig = '';
        lastMsgSig = '';
        renderRoomDetail(j.data.snapshot);
      } catch (err) {
        alert(err.message);
      } finally {
        btn.disabled = false;
        btn.textContent = '🤖 呼叫 AI 组队参谋';
      }
    }

    $('room-ai-advise-btn')?.addEventListener('click', callRoomAiAdvise);
    $('room-ai-prompt')?.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        callRoomAiAdvise();
      }
    });

    $('room-add-cand-btn')?.addEventListener('click', async () => {
      const q = $('room-cand-search').value.trim();
      if (!q || !currentRoomId) return;
      try {
        let appid = q;
        if (!/^\d+$/.test(q)) {
          const hits = await window.PMG_AUTH.authJson(`/api/search?q=${encodeURIComponent(q)}&limit=1`);
          if (!hits.data.length) { alert('未找到该游戏'); return; }
          appid = hits.data[0].appid;
        }
        const j = await window.PMG_AUTH.authJson(`/api/rooms/${currentRoomId}/candidates`, {
          method: 'POST',
          body: JSON.stringify({ appid }),
        });
        $('room-cand-search').value = '';
        renderRoomDetail(j.data);
      } catch (err) { alert(err.message); }
    });

    $('room-lock-box')?.addEventListener('click', e => {
      const btn = e.target.closest('[data-lp-action]');
      if (!btn || !currentRoomId) return;
      const act = btn.dataset.lpAction;
      if (act === 'agree') respondLock(true);
      else if (act === 'disagree') respondLock(false);
      else if (act === 'cancel') cancelLock();
    });

    $('room-candidates')?.addEventListener('click', async e => {
      const voteBtn = e.target.closest('[data-vote-app]');
      if (voteBtn && currentRoomId) {
        try {
          const j = await window.PMG_AUTH.authJson(`/api/rooms/${currentRoomId}/vote`, {
            method: 'POST',
            body: JSON.stringify({ appid: voteBtn.dataset.voteApp, score: Number(voteBtn.dataset.score) }),
          });
          lastCandSig = '';
          renderRoomDetail(j.data);
        } catch (err) { alert(err.message); }
        return;
      }
      const lockBtn = e.target.closest('[data-propose-lock]');
      if (lockBtn && currentRoomId) {
        try {
          const j = await window.PMG_AUTH.authJson(`/api/rooms/${currentRoomId}/lock-proposal`, {
            method: 'POST',
            body: JSON.stringify({ appid: lockBtn.dataset.proposeLock }),
          });
          lastLockSig = '';
          renderRoomDetail(j.data);
        } catch (err) { alert(err.message); }
      }
    });

    $('rooms-detail-pane')?.addEventListener('click', async e => {
      const btn = e.target.closest('.room-push-cand');
      if (!btn || !currentRoomId) return;
      try {
        const j = await window.PMG_AUTH.authJson(`/api/rooms/${currentRoomId}/candidates`, {
          method: 'POST',
          body: JSON.stringify({ appid: btn.dataset.appid }),
        });
        lastCandSig = '';
        renderRoomDetail(j.data);
      } catch (err) { alert(err.message); }
    });

    window.addEventListener('pmg:auth-changed', () => {
      lastHeadSig = '';
      lastLockSig = '';
      lastCandSig = '';
      lastMsgSig = '';
      loadInvites();
    });

    document.querySelector('nav button[data-view="rooms"]')?.addEventListener('click', () => {
      if (currentRoomId) {
        refreshRoomDetail(true).then(s => { if (s && currentRoomId) startPolling(s.realtime || null); });
      } else {
        loadLobby();
      }
    });
    document.querySelectorAll('nav button').forEach(b => {
      if (b.dataset.view !== 'rooms') {
        b.addEventListener('click', stopPolling);
      }
    });

    if (inviteTimer) clearInterval(inviteTimer);
    inviteTimer = setInterval(() => {
      if (window.PMG_AUTH?.getUser?.() && !$('rooms-lobby-pane')?.hidden) {
        loadInvites();
      }
    }, 12000);
    loadInvites();
  }

  window.PMG_ROOMS = { openCreateWithDraft, loadLobby, loadInvites };
  initRooms();
})();
