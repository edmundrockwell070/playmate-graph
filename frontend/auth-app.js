/**
 * auth-app.js — 登录/注册门户、Token 会话管理、顶部用户徽章与个人中心
 */
'use strict';

(() => {
  const TOKEN_KEY = 'pmg_jwt_token';
  const GUEST_KEY = 'pmg_guest_mode';
  const ASPECT_LABELS = {
    gameplay: '玩法 / 操作',
    story: '剧情 / 叙事',
    visual: '画面 / 美术',
    performance: '优化 / 稳定性',
    online: '服务器 / 联机',
    value: '付费 / 性价比',
  };
  const SLOT_LABELS = {
    morning: '上午',
    afternoon: '下午',
    evening: '晚上 (工作日)',
    late_night: '深夜',
    weekend: '周末为主',
    flexible: '时间灵活',
  };

  let currentUser = null;
  let currentStatesTab = 'owned';

  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  function getToken() {
    return sessionStorage.getItem(TOKEN_KEY) || '';
  }

  function setToken(token) {
    if (token) {
      sessionStorage.setItem(TOKEN_KEY, token);
      sessionStorage.removeItem(GUEST_KEY);
    } else {
      sessionStorage.removeItem(TOKEN_KEY);
    }
  }

  async function authFetch(path, options = {}) {
    const headers = new Headers(options.headers || {});
    const token = getToken();
    if (token) headers.set('Authorization', `Bearer ${token}`);
    if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) {
      headers.set('Content-Type', 'application/json');
    }
    const resp = await fetch(path, { ...options, headers });
    if (resp.status === 401 && token) {
      // Token invalid/expired
      setToken('');
      currentUser = null;
      renderAuthState();
    }
    return resp;
  }

  async function authJson(path, options = {}) {
    const resp = await authFetch(path, options);
    let payload = null;
    try {
      payload = await resp.json();
    } catch (_) {
      payload = null;
    }
    if (!resp.ok) {
      const detail = payload?.detail || payload?.error || resp.statusText || '请求失败';
      throw new Error(`${resp.status} ${detail}`);
    }
    return payload;
  }

  function openView(viewName) {
    const btn = document.querySelector(`nav button[data-view="${viewName}"]`);
    if (btn) btn.click();
  }

  function showAuthGate(defaultTab = 'login') {
    const gate = $('auth-gate');
    const shell = $('app-shell');
    if (gate) gate.hidden = false;
    if (shell) shell.hidden = true;
    switchGateTab(defaultTab);
  }

  function showAppShell() {
    const gate = $('auth-gate');
    const shell = $('app-shell');
    if (gate) gate.hidden = true;
    if (shell) shell.hidden = false;
  }

  function switchGateTab(tab) {
    const isLogin = tab === 'login';
    $('gate-tab-login')?.classList.toggle('on', isLogin);
    $('gate-tab-register')?.classList.toggle('on', !isLogin);
    if ($('gate-login-form')) $('gate-login-form').hidden = !isLogin;
    if ($('gate-register-form')) $('gate-register-form').hidden = isLogin;
    if ($('auth-gate-msg')) {
      $('auth-gate-msg').textContent = '';
      $('auth-gate-msg').className = 'muted';
    }
  }

  function setGateMsg(text, isError = false) {
    const el = $('auth-gate-msg');
    if (!el) return;
    el.textContent = text;
    el.className = isError ? 'err' : 'muted';
  }

  function renderHeaderUser() {
    const box = $('header-user-bar');
    if (!box) return;
    if (!currentUser) {
      box.innerHTML = `
        <span class="badge">访客模式</span>
        <button type="button" class="btn" id="hdr-login-btn" style="padding:7px 14px;font-size:12.5px">登录 / 注册</button>
      `;
      $('hdr-login-btn').onclick = () => showAuthGate('login');
      return;
    }
    const counts = currentUser.game_counts || {};
    const steamBadge = currentUser.steam_id
      ? `<span class="badge coop" title="SteamID64: ${esc(currentUser.steam_id)}">Steam 已绑</span>`
      : currentUser.is_demo
        ? '<span class="badge">演示画像</span>'
        : '<span class="badge">未绑 Steam</span>';
    box.innerHTML = `
      <button type="button" class="user-pill" id="hdr-profile-btn" title="进入个人中心">
        <span class="user-avatar">${esc((currentUser.nickname || currentUser.username || 'U').slice(0, 1).toUpperCase())}</span>
        <span>
          <strong>${esc(currentUser.nickname || currentUser.username)}</strong>
          <small>拥有 ${counts.owned || 0} · 想玩 ${counts.wishlist || 0}</small>
        </span>
        ${steamBadge}
      </button>
      <button type="button" class="btn ghost" id="hdr-logout-btn" style="padding:7px 12px;font-size:12px">退出</button>
    `;
    $('hdr-profile-btn').onclick = () => openView('profile');
    $('hdr-logout-btn').onclick = () => {
      setToken('');
      sessionStorage.removeItem(GUEST_KEY);
      currentUser = null;
      window.dispatchEvent(new CustomEvent('pmg:auth-changed', { detail: null }));
      renderAuthState();
      showAuthGate('login');
    };
  }

  function renderAuthState() {
    renderHeaderUser();
    if (currentUser) {
      showAppShell();
      renderProfileView();
    } else if (sessionStorage.getItem(GUEST_KEY) === '1') {
      showAppShell();
      renderProfileView();
    } else {
      showAuthGate('login');
    }
  }

  async function refreshUser() {
    if (!getToken()) {
      currentUser = null;
      renderAuthState();
      return null;
    }
    try {
      const j = await authJson('/api/me');
      currentUser = j.data;
    } catch (_) {
      setToken('');
      currentUser = null;
    }
    window.dispatchEvent(new CustomEvent('pmg:auth-changed', { detail: currentUser }));
    renderAuthState();
    return currentUser;
  }

  async function handleLogin(account, password) {
    setGateMsg('正在验证登录…');
    try {
      const j = await authJson('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({ account, password }),
      });
      setToken(j.data.token);
      currentUser = j.data.user;
      setGateMsg('');
      window.dispatchEvent(new CustomEvent('pmg:auth-changed', { detail: currentUser }));
      renderAuthState();
      openView('rooms');
    } catch (err) {
      setGateMsg(err.message, true);
    }
  }

  async function handleRegister(e) {
    e.preventDefault();
    const form = e.target;
    const body = {
      account: form.account.value.trim(),
      password: form.password.value,
      nickname: form.nickname.value.trim() || null,
      active_slot: form.active_slot.value,
      steam_account: form.steam_account.value.trim() || null,
    };
    setGateMsg('正在注册并初始化账号…');
    try {
      const j = await authJson('/api/auth/register', {
        method: 'POST',
        body: JSON.stringify(body),
      });
      setToken(j.data.token);
      currentUser = j.data.user;
      const sync = j.data.steam_sync;
      if (sync && !sync.ok) {
        alert(`注册成功！但 Steam 游戏库暂未同步成功：${sync.message}\n你之后仍可在个人中心点击同步或克隆演示画像。`);
      }
      setGateMsg('');
      window.dispatchEvent(new CustomEvent('pmg:auth-changed', { detail: currentUser }));
      renderAuthState();
      openView('rooms');
    } catch (err) {
      setGateMsg(err.message, true);
    }
  }

  // ---------------- 个人中心渲染 ----------------
  async function renderProfileView() {
    const host = $('profile-root');
    if (!host) return;
    if (!currentUser) {
      host.innerHTML = `
        <div class="card">
          <h2>当前为访客浏览模式</h2>
          <p class="muted">登录后可以绑定 SteamID、保存偏好标签与预算、收藏/屏蔽游戏、使用组队房间和完整 AI 会话历史。</p>
          <div class="row" style="margin-top:14px">
            <button type="button" class="btn" id="prof-go-login">立即登录 / 注册</button>
          </div>
        </div>
      `;
      $('prof-go-login').onclick = () => showAuthGate('login');
      return;
    }

    const prefs = currentUser.preferences || {};
    const counts = currentUser.game_counts || {};
    const mod = currentUser.moderation || {};
    const likedTags = (prefs.liked_tags || []).join(', ');
    const avoidSet = new Set(prefs.avoid_aspects || []);

    host.innerHTML = `
      <div class="profile-grid">
        <div class="card">
          <h2>账号信息与作息设置</h2>
          <p class="muted">账号名：<code>${esc(currentUser.username)}</code> · SteamID：<code>${esc(currentUser.steam_id || '未绑定')}</code></p>
          ${mod.warning_count ? `<div class="notif-warning-box"><strong>⚠️ 累计收到 ${esc(mod.warning_count)} 次官方警告</strong>${mod.last_warning_note ? `<div class="muted" style="margin-top:4px">${esc(mod.last_warning_note)}</div>` : ''}<div style="margin-top:8px"><button type="button" class="btn ghost" id="prof-open-notifs">查看官方通知</button></div></div>` : ''}
          <form id="prof-basic-form" style="margin-top:12px">
            <div class="row">
              <label class="muted">展示昵称 <input name="nickname" value="${esc(currentUser.nickname)}" maxlength="40" required></label>
              <label class="muted">常玩时段
                <select name="active_slot">
                  ${Object.entries(SLOT_LABELS).map(([k, v]) => `<option value="${k}" ${currentUser.active_slot === k ? 'selected' : ''}>${v}</option>`).join('')}
                </select>
              </label>
            </div>
            <div style="margin-top:10px">
              <label class="muted">个人简介<br>
                <input name="bio" value="${esc(currentUser.bio || '')}" maxlength="200" placeholder="例如：工作日晚上在线，喜欢合作建造" style="width:100%;margin-top:6px">
              </label>
            </div>
            <div class="row" style="margin-top:12px">
              <button type="submit" class="btn">保存资料</button>
              <span class="muted" id="prof-basic-msg"></span>
            </div>
          </form>

          <hr style="border:0;border-top:1px solid var(--line);margin:16px 0">
          <h3 style="font-size:14px;margin-bottom:6px">账号安全 · 修改密码</h3>
          ${currentUser.is_demo
            ? '<p class="muted" style="font-size:12px">当前为共享演示体验账号，不支持修改密码；如需设置独立密码请注册个人账号。</p>'
            : `
              <form id="prof-password-form" style="margin-top:8px">
                <div class="row" style="gap:8px;flex-wrap:wrap">
                  <input name="current_password" type="password" required placeholder="当前密码" style="flex:1;min-width:130px">
                  <input name="new_password" type="password" minlength="6" required placeholder="新密码（至少6位）" style="flex:1;min-width:140px">
                  <input name="confirm_password" type="password" minlength="6" required placeholder="确认新密码" style="flex:1;min-width:130px">
                </div>
                <div class="row" style="margin-top:10px">
                  <button type="submit" class="btn ghost">修改密码</button>
                  <span class="muted" id="prof-pwd-msg"></span>
                </div>
              </form>
            `}
        </div>

        <div class="card">
          <h2>口味偏好与避坑维度</h2>
          <form id="prof-pref-form">
            <div>
              <label class="muted">偏好标签（英文逗号分隔，如 Co-op, Survival, Roguelike）<br>
                <input name="liked_tags" value="${esc(likedTags)}" placeholder="Co-op, Action, Indie" style="width:100%;margin-top:6px">
              </label>
            </div>
            <div class="row" style="margin-top:10px">
              <label class="muted">默认预算上限 (USD)
                <input type="number" step="0.5" min="0" name="budget_usd" value="${prefs.budget_usd ?? ''}" placeholder="不限" style="min-width:120px;width:130px">
              </label>
            </div>
            <div style="margin-top:10px">
              <div class="muted" style="margin-bottom:6px">重点避坑方面（AI 推荐与组队选游会优先提示这些风险）：</div>
              <div class="chips">
                ${Object.entries(ASPECT_LABELS).map(([k, label]) => `
                  <label class="chip ${avoidSet.has(k) ? 'on' : ''}" style="display:inline-flex;align-items:center;gap:6px">
                    <input type="checkbox" name="avoid_aspects" value="${k}" ${avoidSet.has(k) ? 'checked' : ''} style="min-width:0;width:15px;height:15px">
                    ${label}
                  </label>
                `).join('')}
              </div>
            </div>
            <div class="row" style="margin-top:12px">
              <button type="submit" class="btn">保存偏好</button>
              <span class="muted" id="prof-pref-msg"></span>
            </div>
          </form>
        </div>

        <div class="card">
          <h2>Steam 游戏库绑定与同步（1 对 1）</h2>
          <p class="muted">一个账号仅对应绑定一个 SteamID64。未绑定时可填写 SteamID 或主页链接绑定；已绑定后可随时刷新同步、换绑新号或解绑。</p>
          <div class="row" style="margin-top:12px;flex-wrap:wrap">
            <input id="prof-steam-input" value="${esc(currentUser.steam_id || '')}" ${currentUser.steam_id ? 'disabled' : ''} placeholder="17位 SteamID64 或 steamcommunity.com 链接" style="flex:1;min-width:190px">
            ${currentUser.steam_id
              ? `
                <button type="button" class="btn" id="prof-steam-sync-btn">刷新同步游戏库</button>
                <button type="button" class="btn ghost" id="prof-steam-rebind-toggle">换绑 SteamID</button>
                <button type="button" class="btn ghost" id="prof-steam-unbind-btn" style="border-color:rgba(255,107,107,.5);color:var(--bad)">解绑</button>
              `
              : '<button type="button" class="btn" id="prof-steam-bind-btn">绑定并同步</button>'}
          </div>
          ${currentUser.steam_id ? `
            <div id="prof-steam-rebind-box" hidden style="margin-top:10px;padding:10px 12px;border-radius:10px;background:var(--panel2);border:1px solid var(--line)">
              <div class="row" style="gap:8px;flex-wrap:wrap">
                <input id="prof-steam-rebind-input" placeholder="输入新的 17 位 SteamID64 或个人主页链接" style="flex:1;min-width:200px">
                <button type="button" class="btn" id="prof-steam-rebind-submit">确认换绑</button>
                <button type="button" class="btn ghost" id="prof-steam-rebind-cancel">取消</button>
              </div>
              <label class="muted" style="display:inline-flex;align-items:center;gap:6px;margin-top:8px;font-size:12px">
                <input type="checkbox" id="prof-steam-replace-lib" checked style="min-width:0;width:15px;height:15px">
                换绑时替换此前通过旧 SteamID 导入的游戏库
              </label>
            </div>
          ` : ''}
          <p class="muted" id="prof-steam-msg" style="margin-top:8px"></p>

          <hr style="border:0;border-top:1px solid var(--line);margin:16px 0">
          <h3 style="font-size:14px;margin-bottom:6px">没有公开 Steam 库？一键克隆演示画像</h3>
          <p class="muted">用于快速体验“基于游戏库的推荐与组队”，可随时覆盖之前的克隆游戏。</p>
          <div class="row" style="margin-top:10px">
            <select id="prof-demo-select">
              <option value="synthetic-u00007">联机合作型 (synthetic-u00007)</option>
              <option value="synthetic-u00000">沙盒建造型 (synthetic-u00000)</option>
              <option value="synthetic-u00001">FPS/硬核动作型 (synthetic-u00001)</option>
              <option value="synthetic-u00002">剧情休闲型 (synthetic-u00002)</option>
            </select>
            <button type="button" class="btn ghost" id="prof-clone-btn">克隆演示游戏库</button>
          </div>
          <p class="muted" id="prof-clone-msg" style="margin-top:8px"></p>
        </div>

        <div class="card">
          <h2>我的游戏清单（拥有 ${counts.owned || 0} · 想玩 ${counts.wishlist || 0} · 屏蔽 ${counts.ignored || 0}）</h2>
          <div class="row" style="margin-bottom:10px">
            <button type="button" class="chip ${currentStatesTab === 'owned' ? 'on' : ''}" data-state-tab="owned">已拥有 (${counts.owned || 0})</button>
            <button type="button" class="chip ${currentStatesTab === 'wishlist' ? 'on' : ''}" data-state-tab="wishlist">想玩收藏 (${counts.wishlist || 0})</button>
            <button type="button" class="chip ${currentStatesTab === 'ignored' ? 'on' : ''}" data-state-tab="ignored">不感兴趣 (${counts.ignored || 0})</button>
          </div>
          <div id="prof-game-states" class="list" style="max-height:360px;overflow:auto"></div>
        </div>
      </div>
    `;

    if ($('prof-open-notifs')) {
      $('prof-open-notifs').onclick = () => openView('notifications');
    }

    $('prof-basic-form').onsubmit = async e => {
      e.preventDefault();
      const f = e.target;
      $('prof-basic-msg').textContent = '保存中…';
      try {
        const j = await authJson('/api/me/profile', {
          method: 'PUT',
          body: JSON.stringify({
            nickname: f.nickname.value.trim(),
            active_slot: f.active_slot.value,
            bio: f.bio.value.trim(),
          }),
        });
        currentUser = j.data;
        renderHeaderUser();
        $('prof-basic-msg').textContent = '已保存';
      } catch (err) {
        $('prof-basic-msg').textContent = err.message;
      }
    };

    $('prof-pref-form').onsubmit = async e => {
      e.preventDefault();
      const f = e.target;
      const tags = f.liked_tags.value.split(/[,，]/).map(s => s.trim()).filter(Boolean);
      const budgetRaw = f.budget_usd.value.trim();
      const avoid = [...f.querySelectorAll('input[name="avoid_aspects"]:checked')].map(el => el.value);
      $('prof-pref-msg').textContent = '保存中…';
      try {
        const j = await authJson('/api/me/preferences', {
          method: 'PUT',
          body: JSON.stringify({
            liked_tags: tags,
            budget_usd: budgetRaw === '' ? null : Number(budgetRaw),
            avoid_aspects: avoid,
          }),
        });
        currentUser = j.data;
        $('prof-pref-msg').textContent = '偏好已更新';
      } catch (err) {
        $('prof-pref-msg').textContent = err.message;
      }
    };

    if ($('prof-password-form')) {
      $('prof-password-form').onsubmit = async e => {
        e.preventDefault();
        const f = e.target;
        const curPwd = f.current_password.value;
        const newPwd = f.new_password.value;
        const confirmPwd = f.confirm_password.value;
        if (newPwd !== confirmPwd) {
          $('prof-pwd-msg').textContent = '两次输入的新密码不一致';
          return;
        }
        $('prof-pwd-msg').textContent = '正在修改…';
        try {
          const j = await authJson('/api/me/password', {
            method: 'POST',
            body: JSON.stringify({ current_password: curPwd, new_password: newPwd }),
          });
          f.reset();
          $('prof-pwd-msg').textContent = j.data?.message || '密码修改成功';
        } catch (err) {
          $('prof-pwd-msg').textContent = err.message;
        }
      };
    }

    if ($('prof-steam-bind-btn')) {
      $('prof-steam-bind-btn').onclick = async () => {
        const account = $('prof-steam-input').value.trim();
        if (!account) return;
        $('prof-steam-msg').textContent = '正在绑定并尝试同步 Steam 游戏库…';
        try {
          const j = await authJson('/api/me/bind-steam', {
            method: 'POST',
            body: JSON.stringify({ account }),
          });
          currentUser = j.data.user;
          const s = j.data.steam_sync;
          const msg = s?.ok
            ? `绑定成功！已同步 ${s.imported} 款游戏（匹配目录 ${s.matched} 款）`
            : `绑定成功，但暂未同步游戏库：${s?.message || '请稍后重试'}`;
          renderAuthState();
          if ($('prof-steam-msg')) $('prof-steam-msg').textContent = msg;
        } catch (err) {
          $('prof-steam-msg').textContent = err.message;
        }
      };
    }

    if ($('prof-steam-sync-btn')) {
      $('prof-steam-sync-btn').onclick = async () => {
        $('prof-steam-msg').textContent = '正在同步 Steam 游戏库…';
        try {
          const j = await authJson('/api/me/steam-sync', { method: 'POST', body: JSON.stringify({}) });
          currentUser = j.data.user;
          const s = j.data.steam_sync;
          const msg = `同步完成：共 ${s.imported} 款游戏（目录匹配 ${s.matched} 款）`;
          renderAuthState();
          if ($('prof-steam-msg')) $('prof-steam-msg').textContent = msg;
        } catch (err) {
          $('prof-steam-msg').textContent = err.message;
        }
      };
    }

    if ($('prof-steam-rebind-toggle')) {
      $('prof-steam-rebind-toggle').onclick = () => {
        const box = $('prof-steam-rebind-box');
        if (box) box.hidden = !box.hidden;
      };
    }
    if ($('prof-steam-rebind-cancel')) {
      $('prof-steam-rebind-cancel').onclick = () => {
        if ($('prof-steam-rebind-box')) $('prof-steam-rebind-box').hidden = true;
      };
    }
    if ($('prof-steam-rebind-submit')) {
      $('prof-steam-rebind-submit').onclick = async () => {
        const account = $('prof-steam-rebind-input')?.value.trim();
        if (!account) return;
        const replaceLib = Boolean($('prof-steam-replace-lib')?.checked);
        $('prof-steam-msg').textContent = '正在换绑 SteamID 并同步游戏库…';
        try {
          const j = await authJson('/api/me/rebind-steam', {
            method: 'POST',
            body: JSON.stringify({ account, replace_steam_library: replaceLib }),
          });
          currentUser = j.data.user;
          const s = j.data.steam_sync;
          const msg = s?.ok
            ? `已换绑至 ${currentUser.steam_id}，同步 ${s.imported} 款游戏（目录匹配 ${s.matched} 款）`
            : `已换绑至 ${currentUser.steam_id}，但暂未同步游戏库：${s?.message || '请稍后重试'}`;
          renderAuthState();
          if ($('prof-steam-msg')) $('prof-steam-msg').textContent = msg;
        } catch (err) {
          $('prof-steam-msg').textContent = err.message;
        }
      };
    }
    if ($('prof-steam-unbind-btn')) {
      $('prof-steam-unbind-btn').onclick = async () => {
        if (!confirm(`确定要解绑当前 SteamID（${currentUser.steam_id}）吗？同时会清理此前通过 Steam 导入的游戏库。`)) return;
        $('prof-steam-msg').textContent = '正在解绑 SteamID…';
        try {
          const j = await authJson('/api/me/steam?clear_steam_library=true', { method: 'DELETE' });
          currentUser = j.data.user;
          const msg = `已成功解绑 SteamID ${j.data.unbound_steam_id}`;
          renderAuthState();
          if ($('prof-steam-msg')) $('prof-steam-msg').textContent = msg;
        } catch (err) {
          $('prof-steam-msg').textContent = err.message;
        }
      };
    }

    $('prof-clone-btn').onclick = async () => {
      const uid = $('prof-demo-select').value;
      $('prof-clone-msg').textContent = '正在克隆演示画像…';
      try {
        const j = await authJson('/api/me/clone-demo', {
          method: 'POST',
          body: JSON.stringify({ synthetic_uid: uid }),
        });
        currentUser = j.data.user;
        $('prof-clone-msg').textContent = `已导入 ${j.data.imported} 款演示游戏！`;
        renderAuthState();
      } catch (err) {
        $('prof-clone-msg').textContent = err.message;
      }
    };

    host.querySelectorAll('[data-state-tab]').forEach(btn => {
      btn.onclick = () => {
        currentStatesTab = btn.dataset.stateTab;
        renderProfileView();
      };
    });

    loadProfileGameStates(currentStatesTab);
  }

  async function loadProfileGameStates(status) {
    const box = $('prof-game-states');
    if (!box || !currentUser) return;
    box.innerHTML = '<div class="loading">加载中…</div>';
    try {
      const j = await authJson(`/api/me/game-states?status=${encodeURIComponent(status)}`);
      const items = j.data.items || [];
      if (!items.length) {
        box.innerHTML = '<div class="empty">当前分类下暂无游戏</div>';
        return;
      }
      box.innerHTML = items.slice(0, 60).map(item => `
        <div class="item">
          <div style="flex:1;min-width:0">
            <div class="name">${esc(item.name)}</div>
            <div class="muted" style="font-size:11.5px">
              AppID ${esc(item.appid)} · 来源 ${esc(item.source)}
              ${item.playtime_minutes ? ` · 时长 ${Math.round(item.playtime_minutes / 60)}h` : ''}
            </div>
          </div>
          <button type="button" class="btn ghost" data-del-state="${esc(item.appid)}" style="padding:5px 10px;font-size:12px">移除</button>
        </div>
      `).join('');
      box.querySelectorAll('[data-del-state]').forEach(btn => {
        btn.onclick = async () => {
          await authJson(`/api/me/game-states/${encodeURIComponent(btn.dataset.delState)}`, { method: 'DELETE' });
          await refreshUser();
        };
      });
    } catch (err) {
      box.innerHTML = `<div class="err">${esc(err.message)}</div>`;
    }
  }

  async function markGameState(appid, status) {
    if (!currentUser) {
      showAuthGate('login');
      return;
    }
    try {
      const j = await authJson(`/api/me/game-states/${encodeURIComponent(appid)}`, {
        method: 'PUT',
        body: JSON.stringify({ status }),
      });
      currentUser = j.data.user;
      renderHeaderUser();
      return true;
    } catch (err) {
      alert(err.message);
      return false;
    }
  }

  // ---------------- 初始化事件绑定 ----------------
  function initAuthGate() {
    $('gate-tab-login')?.addEventListener('click', () => switchGateTab('login'));
    $('gate-tab-register')?.addEventListener('click', () => switchGateTab('register'));

    $('gate-login-form')?.addEventListener('submit', e => {
      e.preventDefault();
      handleLogin(e.target.account.value.trim(), e.target.password.value);
    });
    $('gate-register-form')?.addEventListener('submit', handleRegister);

    document.querySelectorAll('[data-demo-account]').forEach(btn => {
      btn.addEventListener('click', () => {
        handleLogin(btn.dataset.demoAccount, 'playmate123');
      });
    });

    $('gate-guest-btn')?.addEventListener('click', () => {
      sessionStorage.setItem(GUEST_KEY, '1');
      renderAuthState();
    });

    document.addEventListener('click', async e => {
      const profileBtn = e.target.closest('[data-user-profile]');
      if (profileBtn) {
        const uid = profileBtn.dataset.userProfile;
        if (uid) openUserProfile(uid);
        return;
      }
      const copyBtn = e.target.closest('[data-copy-text]');
      if (copyBtn) {
        const val = copyBtn.dataset.copyText;
        if (val) await copyText(val, copyBtn);
        return;
      }
      const btn = e.target.closest('.pmg-mark-state');
      if (!btn) return;
      const appid = btn.dataset.appid;
      const status = btn.dataset.status;
      if (!appid || !status) return;
      const ok = await markGameState(appid, status);
      if (ok) {
        btn.textContent = status === 'wishlist' ? '已想玩' : status === 'ignored' ? '已屏蔽' : '已拥有';
        btn.disabled = true;
      }
    });

    $('user-profile-close')?.addEventListener('click', () => $('user-profile-dialog')?.close());
  }

  async function copyText(text, triggerBtn = null) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
      }
      if (triggerBtn) {
        const prev = triggerBtn.textContent;
        triggerBtn.textContent = '已复制';
        setTimeout(() => { triggerBtn.textContent = prev; }, 1400);
      }
    } catch {
      alert(`请手动复制：${text}`);
    }
  }

  async function openUserProfile(userId) {
    const dlg = $('user-profile-dialog');
    const body = $('user-profile-body');
    if (!dlg || !body) return;
    $('user-profile-title').textContent = '加载玩家主页…';
    $('up-sub').textContent = '';
    $('up-avatar').textContent = '…';
    body.innerHTML = '<div class="loading">正在读取玩家公开信息与 Steam 库…</div>';
    if (!dlg.open) dlg.showModal();
    try {
      const j = await authJson(`/api/users/${encodeURIComponent(userId)}/profile`);
      const u = j.data;
      const pref = u.preferences || {};
      const counts = u.game_counts || {};
      const games = u.sample_coop_games || [];
      $('user-profile-title').textContent = u.nickname || u.username;
      $('up-avatar').textContent = (u.nickname || u.username || '?').slice(0, 1);
      $('up-sub').innerHTML = `@${esc(u.username)} · ${esc(SLOT_LABELS[u.active_slot] || u.active_slot || '晚上')} ${u.is_demo ? '· <span class="badge">演示队友</span>' : ''}`;
      body.innerHTML = `
        <p style="font-size:13px;line-height:1.6;margin:0">${u.bio ? esc(u.bio) : '<span class="muted">这位玩家还没有填写个人简介。</span>'}</p>

        <div class="up-steam-box">
          <div>
            <div class="muted" style="font-size:11.5px">SteamID64（加好友凭证）</div>
            <div style="font-size:13.5px;font-weight:700;margin-top:2px">
              ${u.steam_id ? `<code>${esc(u.steam_id)}</code>` : '<span class="muted">暂未绑定 SteamID</span>'}
            </div>
          </div>
          ${u.steam_id ? `
            <div class="row">
              <button type="button" class="btn ghost" data-copy-text="${esc(u.steam_id)}" style="padding:5px 10px;font-size:12px">复制 SteamID</button>
              ${u.steam_profile_url ? `<a class="btn" href="${esc(u.steam_profile_url)}" target="_blank" rel="noopener" style="padding:5px 10px;font-size:12px;text-decoration:none">打开 Steam 主页 ↗</a>` : ''}
            </div>
          ` : ''}
        </div>

        <div class="up-section">
          <div class="muted" style="font-size:12px">偏好与游戏库概览</div>
          <div class="tags" style="margin-top:6px">
            <span class="badge coop">游戏库 ${counts.owned ?? 0} 款</span>
            <span class="badge">想玩 ${counts.wishlist ?? 0} 款</span>
            <span class="badge">单款预算 ${pref.budget_usd != null ? `$${pref.budget_usd} USD` : '不限'}</span>
            ${(pref.liked_tags || []).map(t => `<span class="tag">${esc(t)}</span>`).join('')}
            ${(pref.avoid_aspects || []).map(a => `<span class="badge">避雷 ${esc(ASPECT_LABELS[a] || a)}</span>`).join('')}
          </div>
        </div>

        <div class="up-section">
          <div class="muted" style="font-size:12px">常玩 / 已拥有的代表联机游戏</div>
          ${games.length ? games.map(g => `
            <div class="up-game-row">
              <div>
                <strong>${esc(g.name)}</strong>
                <div class="muted" style="font-size:11px">${esc((g.tags || []).slice(0, 3).join(' · '))}</div>
              </div>
              <span class="badge">${g.playtime_hours ? `${g.playtime_hours} 小时` : '已拥有'}</span>
            </div>
          `).join('') : '<div class="muted" style="font-size:12px;margin-top:6px">暂无公开的联机游戏库记录（可按标签偏好一起匹配）。</div>'}
        </div>
      `;
    } catch (err) {
      body.innerHTML = `<div class="err">${esc(err.message)}</div>`;
    }
  }

  window.PMG_AUTH = {
    getToken,
    getUser: () => currentUser,
    authFetch,
    authJson,
    refreshUser,
    openView,
    showAuthGate,
    markGameState,
    openUserProfile,
    copyText,
    SLOT_LABELS,
    ASPECT_LABELS,
  };

  initAuthGate();
  refreshUser();
})();
