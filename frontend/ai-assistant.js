/**
 * ai-assistant.js — AI 选游与评论证据问答页（SSE 流式对话 + 证据溯源 + 一键建房草稿）
 */
'use strict';

(() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  let activeSessionId = null;
  let sending = false;

  function formatPrice(g) {
    if (g.is_free || g.price_usd === 0) return '免费';
    if (typeof g.price_usd === 'number') return `$${g.price_usd.toFixed(2)}`;
    return '价格未知';
  }

  function renderMarkdownLite(text) {
    // Escape HTML first, then format lightweight headings, bold, code, and [#id] badges.
    let html = esc(text || '');
    html = html.replace(/^### (.+)$/gm, '<h4 style="margin:10px 0 6px;color:var(--acc2)">$1</h4>');
    html = html.replace(/^&gt; (.+)$/gm, '<div class="ai-quote">$1</div>');
    html = html.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
    html = html.replace(/`([^`]+)`/g, '<code>$1</code>');
    html = html.replace(/\[#(\d+)\]/g, '<span class="badge">[#$1]</span>');
    html = html.replace(/\n/g, '<br>');
    return html;
  }

  function renderAttachments(msg) {
    const parts = [];
    const games = msg.cited_games || [];
    if (games.length) {
      parts.push(`
        <div class="ai-subblock">
          <div class="muted" style="font-size:11.5px;margin-bottom:6px">涉及游戏（点击查看详情 / 标记状态）：</div>
          <div class="ai-game-grid">
            ${games.map(g => `
              <div class="ai-game-card">
                <div class="row" style="justify-content:space-between;align-items:start">
                  <strong style="font-size:13px">${esc(g.zh_name ? `${g.zh_name} · ${g.name}` : g.name)}</strong>
                  <span class="badge">${esc(formatPrice(g))}</span>
                </div>
                <div class="muted" style="font-size:11.5px;margin-top:4px">
                  ${(g.coop || g.multiplayer) ? '支持联机' : '单机为主'}
                  ${g.has_deep_review === true ? ' · 含500款深度评论' : g.has_deep_review === false ? ' · 暂无深度样本' : ''}
                  ${g.owned_by_user ? ' · 你已拥有' : ''}
                </div>
                <div class="row" style="margin-top:8px;gap:6px">
                  <a href="/static/review-analysis.html?v=selected-game-1" target="_blank" class="btn ghost" style="padding:3px 8px;font-size:11px">看评价页</a>
                  <button type="button" class="btn ghost pmg-mark-state" data-appid="${esc(g.appid)}" data-status="wishlist" style="padding:3px 8px;font-size:11px">❤ 想玩</button>
                  <button type="button" class="btn ghost pmg-mark-state" data-appid="${esc(g.appid)}" data-status="ignored" style="padding:3px 8px;font-size:11px">🚫 屏蔽</button>
                </div>
              </div>
            `).join('')}
          </div>
        </div>
      `);
    }

    const reviews = msg.cited_reviews || [];
    if (reviews.length) {
      parts.push(`
        <details class="ai-subblock" open>
          <summary style="cursor:pointer;color:var(--acc);font-size:12.5px">查看引用的 Steam 真实玩家原话（${reviews.length} 条）</summary>
          <div style="margin-top:8px;display:grid;gap:6px">
            ${reviews.map(r => `
              <div class="ai-ev-item">
                <div class="row" style="justify-content:space-between;font-size:11.5px">
                  <span><strong>${esc(r.game_name)}</strong> · ${esc(r.aspect_name || r.aspect)} ·
                    <span style="color:${r.polarity === 'positive' ? 'var(--acc2)' : 'var(--bad)'}">${r.polarity === 'positive' ? '正向' : '负向'}</span>
                  </span>
                  <span class="muted">评论 #${esc(r.recommendationid)}</span>
                </div>
                <div style="font-size:12.5px;margin-top:4px;line-height:1.6">“${esc(r.evidence)}”</div>
              </div>
            `).join('')}
          </div>
        </details>
      `);
    }

    if (msg.room_draft) {
      const d = msg.room_draft;
      const draftJson = esc(JSON.stringify(d));
      parts.push(`
        <div class="ai-draft-box">
          <div>
            <strong>组队房间草稿：${esc(d.title)}</strong>
            <div class="muted" style="font-size:12px">
              人数上限 ${d.max_members} 人 · 预算 ${d.budget_usd != null ? `$${d.budget_usd}` : '不限'}
              ${d.candidates?.length ? ` · 初始候选 ${d.candidates.length} 款` : ''}
            </div>
          </div>
          <button type="button" class="btn ai-create-room-btn" data-draft="${draftJson}">🚀 一键去建房</button>
        </div>
      `);
    }
    return parts.join('');
  }

  function appendBubble(role, content, extra = {}) {
    const feed = $('ai-messages');
    if (!feed) return null;
    const empty = feed.querySelector('.empty');
    if (empty) empty.remove();

    const wrap = document.createElement('div');
    wrap.className = `ai-msg ${role === 'user' ? 'ai-msg-user' : 'ai-msg-bot'}`;
    wrap.innerHTML = `
      <div class="ai-msg-role">${role === 'user' ? '我' : 'AI 选游顾问'}</div>
      <div class="ai-msg-body">${role === 'user' ? esc(content).replace(/\n/g, '<br>') : renderMarkdownLite(content)}</div>
      <div class="ai-msg-attach">${renderAttachments(extra)}</div>
    `;
    feed.appendChild(wrap);
    feed.scrollTop = feed.scrollHeight;
    return wrap;
  }

  async function loadConfig() {
    const badge = $('ai-model-badge');
    if (!badge) return;
    try {
      const j = await window.PMG_AUTH.authJson('/api/ai/config');
      const d = j.data;
      const lim = d.limits || {};
      const me = window.PMG_AUTH.getUser();
      if (!d.configured) {
        badge.textContent = '当前未配置云端 API Key · 运行本地 RAG 检索助手模式';
        badge.className = 'badge';
      } else if (!me && !lim.allow_guest_llm) {
        badge.textContent = `已接入 ${d.model} · 游客仅本地 RAG 模式（登录后可用大模型）`;
        badge.className = 'badge';
      } else {
        const quotaTxt = lim.daily_user_limit > 0
          ? ` · 今日已用 ${lim.user_used_today ?? 0}/${lim.daily_user_limit}`
          : '';
        badge.textContent = `已接入大模型：${d.model} (${d.provider})${quotaTxt}`;
        badge.className = 'badge coop';
      }
    } catch (_) {
      badge.textContent = '配置检查失败';
    }
  }

  async function loadSessions() {
    const list = $('ai-session-list');
    if (!list) return;
    if (!window.PMG_AUTH.getUser()) {
      list.innerHTML = '<div class="muted" style="font-size:12px">访客模式下刷新页面会清空对话；登录后自动保存历史会话。</div>';
      return;
    }
    try {
      const j = await window.PMG_AUTH.authJson('/api/ai/sessions');
      const items = j.data || [];
      if (!items.length) {
        list.innerHTML = '<div class="muted" style="font-size:12px">暂无历史会话</div>';
        return;
      }
      list.innerHTML = items.map(s => `
        <div class="ai-sess-item ${s.id === activeSessionId ? 'on' : ''}" data-sess-id="${s.id}">
          <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(s.title)}</span>
          <button type="button" class="btn ghost" data-del-sess="${s.id}" style="padding:2px 6px;font-size:11px">×</button>
        </div>
      `).join('');

      list.querySelectorAll('[data-sess-id]').forEach(el => {
        el.onclick = e => {
          if (e.target.closest('[data-del-sess]')) return;
          openSession(Number(el.dataset.sessId));
        };
      });
      list.querySelectorAll('[data-del-sess]').forEach(btn => {
        btn.onclick = async e => {
          e.stopPropagation();
          const sid = Number(btn.dataset.delSess);
          await window.PMG_AUTH.authJson(`/api/ai/sessions/${sid}`, { method: 'DELETE' });
          if (activeSessionId === sid) {
            activeSessionId = null;
            $('ai-messages').innerHTML = '<div class="empty">选择左侧会话或直接输入问题开始选游</div>';
          }
          loadSessions();
        };
      });
    } catch (err) {
      list.innerHTML = `<div class="err">${esc(err.message)}</div>`;
    }
  }

  async function openSession(sid) {
    activeSessionId = sid;
    const feed = $('ai-messages');
    feed.innerHTML = '<div class="loading">加载历史消息…</div>';
    try {
      const j = await window.PMG_AUTH.authJson(`/api/ai/sessions/${sid}/messages`);
      feed.innerHTML = '';
      for (const m of j.data.messages || []) {
        appendBubble(m.role, m.content, m);
      }
      loadSessions();
    } catch (err) {
      feed.innerHTML = `<div class="err">${esc(err.message)}</div>`;
    }
  }

  async function sendQuestion(text) {
    const q = (text || '').trim();
    if (!q || sending) return;
    sending = true;
    $('ai-send-btn').disabled = true;
    $('ai-tool-status').textContent = '正在检索目录与评论证据…';

    appendBubble('user', q);
    const botBubble = appendBubble('assistant', '思考中…');
    const bodyEl = botBubble.querySelector('.ai-msg-body');
    const attachEl = botBubble.querySelector('.ai-msg-attach');
    let fullText = '';

    try {
      const resp = await window.PMG_AUTH.authFetch('/api/ai/chat', {
        method: 'POST',
        body: JSON.stringify({
          message: q,
          session_id: activeSessionId,
          stream: true,
        }),
      });
      if (!resp.ok) {
        const errJson = await resp.json().catch(() => ({}));
        throw new Error(errJson.detail || resp.statusText);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';
      let currentEvent = 'message';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split(/\r?\n/);
        buffer = lines.pop() || '';
        for (const line of lines) {
          if (line.startsWith('event:')) {
            currentEvent = line.slice(6).trim();
          } else if (line.startsWith('data:')) {
            const raw = line.slice(5).trim();
            if (!raw) continue;
            let data = {};
            try { data = JSON.parse(raw); } catch (_) { continue; }
            if (currentEvent === 'session' && data.session_id) {
              activeSessionId = data.session_id;
            } else if (currentEvent === 'tool') {
              $('ai-tool-status').textContent = `已调用工具：${data.name}`;
            } else if (currentEvent === 'delta') {
              fullText += data.content || '';
              bodyEl.innerHTML = renderMarkdownLite(fullText);
              $('ai-messages').scrollTop = $('ai-messages').scrollHeight;
            } else if (currentEvent === 'citations') {
              attachEl.innerHTML = renderAttachments(data);
              $('ai-messages').scrollTop = $('ai-messages').scrollHeight;
            } else if (currentEvent === 'done') {
              $('ai-tool-status').textContent = `完成（${data.model || ''}）`;
            }
          }
        }
      }
      loadSessions();
    } catch (err) {
      bodyEl.innerHTML = `<div class="err">发送失败：${esc(err.message)}</div>`;
      $('ai-tool-status').textContent = '';
    } finally {
      sending = false;
      $('ai-send-btn').disabled = false;
    }
  }

  function initAssistant() {
    $('ai-new-btn')?.addEventListener('click', () => {
      activeSessionId = null;
      $('ai-messages').innerHTML = '<div class="empty">已开启新对话，试试问我游戏推荐、避坑对比或组队建房吧！</div>';
      loadSessions();
    });

    $('ai-chat-form')?.addEventListener('submit', e => {
      e.preventDefault();
      const input = $('ai-input');
      const text = input.value.trim();
      if (!text) return;
      input.value = '';
      sendQuestion(text);
    });

    document.querySelectorAll('[data-ai-prompt]').forEach(btn => {
      btn.addEventListener('click', () => sendQuestion(btn.dataset.aiPrompt));
    });

    $('ai-messages')?.addEventListener('click', e => {
      const btn = e.target.closest('.ai-create-room-btn');
      if (!btn) return;
      try {
        const draft = JSON.parse(btn.dataset.draft);
        window.PMG_ROOMS?.openCreateWithDraft(draft);
      } catch (_) {}
    });

    window.addEventListener('pmg:auth-changed', () => {
      activeSessionId = null;
      loadConfig();
      loadSessions();
    });

    const navBtn = document.querySelector('nav button[data-view="assistant"]');
    navBtn?.addEventListener('click', () => {
      loadConfig();
      loadSessions();
    });
  }

  initAssistant();
})();
