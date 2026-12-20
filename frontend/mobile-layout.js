/* Responsive drawer, bottom navigation, and SPA back-stack behavior. */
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
  const drawer = $('side-drawer');
  const scrim = $('drawer-scrim');
  const sourceNav = document.querySelector('body > #app-shell > nav');
  if (!drawer || !sourceNav) return;
  const drawerNav = $('drawer-nav');

  const closeDrawer = () => {
    drawer.classList.remove('open');
    scrim?.classList.remove('open');
    drawer.setAttribute('aria-hidden', 'true');
    $('mobile-menu-button')?.setAttribute('aria-expanded', 'false');
  };

  function syncDrawerNav() {
    const srcItems = sourceNav.querySelectorAll('button,a');
    const dstItems = drawerNav.querySelectorAll('button,a');
    srcItems.forEach((src, idx) => {
      const dst = dstItems[idx];
      if (!dst) return;
      dst.classList.toggle('on', src.classList.contains('on'));
      if (src.tagName === 'BUTTON') dst.textContent = src.textContent;
    });
  }

  const openDrawer = () => {
    syncDrawerNav();
    refreshDrawerUser();
    drawer.classList.add('open');
    scrim?.classList.add('open');
    drawer.setAttribute('aria-hidden', 'false');
    $('mobile-menu-button')?.setAttribute('aria-expanded', 'true');
  };

  $('mobile-menu-button')?.addEventListener('click', openDrawer);
  $('drawer-close')?.addEventListener('click', closeDrawer);
  scrim?.addEventListener('click', closeDrawer);

  function buildDrawerNav() {
    drawerNav.innerHTML = '';
    sourceNav.querySelectorAll('button,a').forEach(source => {
      const item = source.cloneNode(true);
      item.removeAttribute('id');
      item.addEventListener('click', event => {
        if (source.tagName === 'BUTTON') {
          event.preventDefault();
          source.click();
          syncDrawerNav();
          closeDrawer();
        }
      });
      drawerNav.appendChild(item);
    });
  }
  buildDrawerNav();

  function refreshDrawerUser() {
    const user = window.PMG_AUTH?.getUser?.();
    const card = $('side-user-card');
    const stats = $('side-stats');
    const logoutBtn = $('drawer-logout');
    const sourceStats = $('stats');
    if (sourceStats && stats) stats.innerHTML = sourceStats.innerHTML;
    if (logoutBtn) logoutBtn.hidden = !user;
    if (!card) return;
    if (!user) {
      card.innerHTML = '<div class="muted">访客模式</div><button type="button" class="btn" style="margin-top:9px;width:100%">登录 / 注册</button>';
      card.querySelector('button')?.addEventListener('click', () => {
        closeDrawer();
        const loginBtn = document.getElementById('hdr-login-btn');
        if (loginBtn) loginBtn.click();
        else document.getElementById('auth-gate')?.scrollIntoView();
      });
      return;
    }
    const name = user.nickname || user.username || '玩家';
    const counts = user.game_counts || {};
    card.innerHTML = '<button type="button" class="user-pill" style="width:100%;border:0;background:transparent;color:inherit;text-align:left"><span class="user-avatar">'
      + esc(String(name).slice(0, 1).toUpperCase())
      + '</span><span><strong>' + esc(name) + '</strong><small>拥有 '
      + esc(counts.owned || 0) + ' · 想玩 ' + esc(counts.wishlist || 0) + '</small></span></button>';
    card.querySelector('button')?.addEventListener('click', () => {
      document.querySelector('nav button[data-view="profile"]')?.click();
      closeDrawer();
    });
  }

  window.addEventListener('pmg:auth-changed', () => setTimeout(() => { refreshDrawerUser(); syncDrawerNav(); }, 0));
  window.addEventListener('pmg:nav-updated', syncDrawerNav);
  window.addEventListener('pmg:overview-loaded', refreshDrawerUser);
  setTimeout(refreshDrawerUser, 300);

  function setBottomActive(view) {
    document.querySelectorAll('[data-bottom-view]').forEach(button => button.classList.toggle('active', button.dataset.bottomView === view));
  }

  function navigate(view, options = {}) {
    const button = sourceNav.querySelector('button[data-view="' + view + '"]');
    if (!button) return;
    if (options.push !== false && location.hash !== '#' + view) history.pushState({view}, '', '#' + view);
    window.__PMG_NAVIGATING = true;
    button.click();
    window.__PMG_NAVIGATING = false;
    setBottomActive(view);
    syncDrawerNav();
    closeDrawer();
  }

  document.querySelectorAll('[data-bottom-view]').forEach(button => button.addEventListener('click', () => navigate(button.dataset.bottomView)));
  $('mobile-post-button')?.addEventListener('click', () => {
    navigate('community');
    setTimeout(() => {
      document.getElementById('community-title')?.focus();
      document.getElementById('community-post-form')?.scrollIntoView({behavior: 'smooth', block: 'center'});
    }, 120);
  });

  sourceNav.querySelectorAll('button[data-view]').forEach(button => button.addEventListener('click', () => {
    if (!window.__PMG_NAVIGATING && location.hash !== '#' + button.dataset.view) {
      history.pushState({view: button.dataset.view}, '', '#' + button.dataset.view);
    }
    setBottomActive(button.dataset.view);
    syncDrawerNav();
    refreshDrawerUser();
  }));

  window.PMG_HANDLE_BACK = () => {
    if (drawer.classList.contains('open')) { closeDrawer(); return true; }
    if (location.hash) { history.back(); return true; }
    return false;
  };
  window.addEventListener('popstate', event => navigate(event.state?.view || location.hash.slice(1) || 'rec', {push: false}));
  if (location.hash.slice(1)) navigate(location.hash.slice(1), {push: false});
  $('drawer-history')?.addEventListener('click', () => { document.getElementById('app-history-button')?.click(); closeDrawer(); });
  $('drawer-logout')?.addEventListener('click', () => { document.getElementById('hdr-logout-btn')?.click(); closeDrawer(); });
})();
