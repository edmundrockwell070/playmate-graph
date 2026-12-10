/* Community feed, post publishing, likes, and comments. */
'use strict';

(() => {
  const $ = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const feed = $('community-feed');
  if (!feed || !window.PMG_AUTH) return;

  let sort = 'recommended';
  let offset = 0;
  const pageSize = 15;
  let loading = false;

  async function request(path, options = {}) {
    return window.PMG_AUTH.authJson(path, options);
  }

  function postMarkup(post) {
    const tags = (post.tags || []).map(tag => `<span class="tag">${esc(tag)}</span>`).join(' ');
    const game = post.game_appid
      ? `<button type="button" class="chip" data-community-game="${esc(post.game_appid)}">🎮 ${esc(post.game_name || `App ${post.game_appid}`)}</button>` : '';
    const owner = Number(window.PMG_AUTH.getUser()?.id) === Number(post.author_id);
    return `<article class="community-post" data-post="${post.id}">
      <div class="community-meta"><strong>${esc(post.author_nickname || post.author_username)}</strong><span>@${esc(post.author_username)}</span><time>${esc(new Date(post.created_at).toLocaleString('zh-CN'))}</time></div>
      <h3>${esc(post.title)}</h3>
      <div class="community-post-body">${esc(post.body)}</div>
      <div class="tags" style="margin-top:9px">${tags}${game}</div>
      <div class="community-actions">
        <button type="button" class="btn ghost" data-like="${post.id}" aria-pressed="${post.liked_by_me}">${post.liked_by_me ? '♥' : '♡'} ${post.like_count}</button>
        <button type="button" class="btn ghost" data-comments="${post.id}">评论 ${post.comment_count}</button>
        ${owner ? `<button type="button" class="btn ghost danger" data-delete="${post.id}">删除</button>` : ''}
        ${owner ? '' : `<button type="button" class="btn ghost" data-friend-post="${post.author_id}">加好友</button><button type="button" class="btn ghost" data-report="${post.id}">举报</button>`}
      </div>
      ${owner ? '' : `<div class="muted" data-friend-status="${post.author_id}" role="status" style="margin-top:6px"></div>`}
      <div class="community-comments" data-comments-panel="${post.id}" hidden></div>
      <form class="community-comments community-report-form" data-report-form="${post.id}" hidden>
        <div class="row"><select name="reason" aria-label="举报原因"><option value="spam">垃圾广告</option><option value="abuse">违规内容</option><option value="harassment">骚扰或仇恨</option><option value="misinformation">虚假信息</option><option value="other">其他</option></select></div>
        <textarea name="details" maxlength="1000" placeholder="补充说明（选填）" style="width:100%;margin-top:8px;min-height:70px"></textarea>
        <div class="row" style="margin-top:8px"><button class="btn" type="submit">提交举报</button><span class="muted" role="status"></span></div>
      </form>
    </article>`;
  }

  async function loadFeed(reset = false) {
    if (loading) return;
    if (reset) {
      offset = 0;
      feed.innerHTML = '<div class="card muted">正在为你整理社区动态…</div>';
    }
    loading = true;
    $('community-more').disabled = true;
    try {
      const data = await request(`/api/community/feed?sort=${sort}&limit=${pageSize}&offset=${offset}`);
      const html = data.items.map(postMarkup).join('');
      if (reset) feed.innerHTML = html || '<div class="card muted">这里还没有帖子，来发布第一条动态吧。</div>';
      else if (html) feed.insertAdjacentHTML('beforeend', html);
      offset += data.items.length;
      $('community-more').hidden = offset >= data.total;
    } catch (error) {
      if (reset) feed.innerHTML = `<div class="card err">社区加载失败：${esc(error.message)}</div>`;
    } finally {
      loading = false;
      $('community-more').disabled = false;
    }
  }

  async function showComments(postId) {
    const panel = feed.querySelector(`[data-comments-panel="${CSS.escape(String(postId))}"]`);
    if (!panel) return;
    if (!panel.hidden) { panel.hidden = true; return; }
    panel.hidden = false;
    panel.innerHTML = '<div class="muted">正在读取评论…</div>';
    try {
      const data = await request(`/api/community/posts/${postId}/comments`);
      const comments = data.items.map(c => `<div class="community-comment"><strong>${esc(c.author_nickname || c.author_username)}</strong> · ${esc(new Date(c.created_at).toLocaleString('zh-CN'))}<br>${esc(c.body)}</div>`).join('');
      panel.innerHTML = `${comments || '<div class="muted">还没有评论。</div>'}
        <form class="community-comment-form" data-comment-form="${postId}" style="margin-top:10px">
          <div class="row"><input name="body" maxlength="1000" required placeholder="写条评论…"><button class="btn" type="submit">发送</button></div>
          <div class="muted" role="status"></div>
        </form>`;
    } catch (error) {
      panel.innerHTML = `<div class="err">${esc(error.message)}</div>`;
    }
  }

  document.querySelectorAll('[data-feed-sort]').forEach(button => button.addEventListener('click', () => {
    sort = button.dataset.feedSort;
    document.querySelectorAll('[data-feed-sort]').forEach(item => {
      const active = item === button;
      item.setAttribute('aria-pressed', String(active));
      item.classList.toggle('ghost', !active);
    });
    loadFeed(true);
  }));

  $('community-more').addEventListener('click', () => loadFeed());
  document.querySelector('nav [data-view="community"]')?.addEventListener('click', () => loadFeed(true));
  window.addEventListener('pmg:auth-changed', () => {
    if ($('v-community')?.classList.contains('on')) loadFeed(true);
    else {
      offset = 0;
      feed.innerHTML = '<div class="card muted">打开社区后加载帖子…</div>';
      $('community-more').hidden = true;
    }
  });

  $('community-post-form').addEventListener('submit', async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const status = $('community-form-status');
    const body = {
      title: form.title.value.trim(),
      body: form.body.value.trim(),
      tags: form.tags.value.split(/[,，]/).map(tag => tag.trim()).filter(Boolean),
      game_appid: form.game_appid.value.trim() || null,
    };
    status.textContent = '正在发布…';
    try {
      await request('/api/community/posts', {method: 'POST', body: JSON.stringify(body)});
      form.reset();
      status.textContent = '发布成功';
      await loadFeed(true);
    } catch (error) {
      status.textContent = error.message.includes('401') ? '请登录后发布帖子。' : `发布失败：${error.message}`;
    }
  });

  feed.addEventListener('click', async event => {
    const like = event.target.closest('[data-like]');
    const comments = event.target.closest('[data-comments]');
    const report = event.target.closest('[data-report]');
    const remove = event.target.closest('[data-delete]');
    const addFriend = event.target.closest('[data-friend-post]');
    const game = event.target.closest('[data-community-game]');
    try {
      if (like) {
        const res = await request(`/api/community/posts/${like.dataset.like}/like`, {method: 'POST'});
        like.setAttribute('aria-pressed', String(Boolean(res.liked)));
        like.textContent = `${res.liked ? '♥' : '♡'} ${res.like_count}`;
      } else if (comments) {
        await showComments(comments.dataset.comments);
      } else if (report) {
        const form = feed.querySelector(`[data-report-form="${CSS.escape(report.dataset.report)}"]`);
        if (form) form.hidden = !form.hidden;
      } else if (remove) {
        if (!confirm('确定删除这条帖子吗？')) return;
        await request(`/api/community/posts/${remove.dataset.delete}`, {method: 'DELETE'});
        await loadFeed(true);
      } else if (addFriend) {
        addFriend.disabled = true;
        try {
          const {data} = await request('/api/social/friend-requests', {
            method: 'POST', body: JSON.stringify({user_id: Number(addFriend.dataset.friendPost)}),
          });
          const status = addFriend.closest('.community-post')?.querySelector('[data-friend-status]');
          if (status) status.textContent = data.message;
          addFriend.textContent = data.relationship === 'friend' ? '已是好友' : data.relationship === 'incoming' ? '查看好友申请' : '申请已发送';
          addFriend.disabled = data.relationship !== 'incoming';
          if (data.relationship === 'incoming') window.PMG_AUTH.openView('social');
        } catch (error) {
          const status = addFriend.closest('.community-post')?.querySelector('[data-friend-status]');
          if (status) status.textContent = error.message.includes('401') ? '请先登录，再添加好友。' : error.message;
          addFriend.disabled = false;
        }
      } else if (game && typeof window.loadRec === 'function') {
        window.loadRec(game.dataset.communityGame);
        window.PMG_AUTH.openView('rec');
      }
    } catch (error) {
      window.alert(error.message);
    }
  });

  feed.addEventListener('submit', async event => {
    const form = event.target.closest('[data-comment-form]');
    if (form) {
      event.preventDefault();
      const status = form.querySelector('[role="status"]');
      status.textContent = '正在发送…';
      try {
        const postId = form.dataset.commentForm;
        await request(`/api/community/posts/${postId}/comments`, {
          method: 'POST', body: JSON.stringify({body: form.body.value.trim()}),
        });
        const panel = feed.querySelector(`[data-comments-panel="${CSS.escape(String(postId))}"]`);
        if (panel) panel.hidden = true;
        await showComments(postId);
        const countBtn = feed.querySelector(`[data-comments="${CSS.escape(String(postId))}"]`);
        const count = panel?.querySelectorAll('.community-comment').length;
        if (countBtn && typeof count === 'number') countBtn.textContent = `评论 ${count}`;
      } catch (error) {
        status.textContent = error.message.includes('401') ? '请登录后评论。' : error.message;
      }
      return;
    }

    const reportForm = event.target.closest('[data-report-form]');
    if (!reportForm) return;
    event.preventDefault();
    const status = reportForm.querySelector('[role="status"]');
    status.textContent = '正在提交…';
    try {
      await request(`/api/community/posts/${reportForm.dataset.reportForm}/report`, {
        method: 'POST',
        body: JSON.stringify({reason: reportForm.reason.value, details: reportForm.details.value.trim()}),
      });
      status.textContent = '举报已提交，等待管理员审核。';
      reportForm.querySelector('button[type="submit"]').disabled = true;
    } catch (error) {
      status.textContent = error.message.includes('401') ? '请登录后举报。' : error.message;
    }
  });
})();
