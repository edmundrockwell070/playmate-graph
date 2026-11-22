/* Perspective graph viewer shared by the game subgraph and community sample. */
function stopGraph3D(host){
  if(host && host._graph3dCleanup){
    host._graph3dCleanup();
    host._graph3dCleanup = null;
  }
}

function renderGraph3D(host, rawNodes, rawEdges){
  stopGraph3D(host);
  if(!rawNodes.length){host.innerHTML='<div class="empty">没有可绘制的游戏</div>';return;}
  const nodes=rawNodes.map((n,i)=>({...n,i,appid:String(n.appid || n.id.split(':')[1] || '')}));
  const byId=new Map(nodes.map(n=>[n.id,n]));
  const edges=rawEdges.filter(e=>byId.has(e.source)&&byId.has(e.target));
  const seed=nodes.find(n=>n.type==='seed') || nodes[0];
  const close=new Set(edges.flatMap(e=>e.source===seed.id?[e.target]:e.target===seed.id?[e.source]:[]));
  const canvas=document.createElement('canvas');
  canvas.className='graph-canvas';
  canvas.tabIndex=0;
  canvas.setAttribute('role','img');
  canvas.setAttribute('aria-label','可旋转的游戏关系图；拖动旋转，滚轮缩放，悬停查看名称，点击游戏节点查看详情');
  const tip=document.createElement('div');
  tip.className='graph-tooltip';
  tip.hidden=true;
  host.replaceChildren(canvas,tip);
  const ctx=canvas.getContext('2d');
  let W=1,H=1,yaw=.38,pitch=-.16,zoom=1,projected=[],hover=null,pressed=null,dragged=false;

  function layout(){
    const radius=Math.min(W,H);
    const count=Math.max(1,nodes.length-1);
    for(const n of nodes){
      if(n===seed){n.x=0;n.y=0;n.z=0;continue;}
      const k=n.i-(n.i>seed.i?1:0);
      const y=1-2*(k+.5)/count;
      const ring=Math.sqrt(Math.max(0,1-y*y));
      const angle=k*2.399963229728653;
      const r=radius*(close.has(n.id)?.245:.36);
      n.x=Math.cos(angle)*ring*r;
      n.y=y*r;
      n.z=Math.sin(angle)*ring*r;
    }
  }
  function project(n){
    const cy=Math.cos(yaw),sy=Math.sin(yaw),cp=Math.cos(pitch),sp=Math.sin(pitch);
    const x=n.x*cy-n.z*sy, z=n.x*sy+n.z*cy;
    const y=n.y*cp-z*sp, depth=n.y*sp+z*cp;
    const scale=700/(700-depth)*zoom;
    return {...n,px:W/2+x*scale,py:H/2+y*scale,depth,
      radius:(n===seed?15:n.i<8?10:8)*Math.max(.65,Math.min(1.7,scale))};
  }
  function draw(){
    ctx.clearRect(0,0,W,H);
    const bg=ctx.createRadialGradient(W/2,H/2,12,W/2,H/2,Math.max(W,H)*.75);
    bg.addColorStop(0,'#15253b');bg.addColorStop(1,'#080f1c');
    ctx.fillStyle=bg;ctx.fillRect(0,0,W,H);
    ctx.save();ctx.translate(W/2,H/2);ctx.strokeStyle='rgba(91,132,182,.12)';
    for(const factor of [.27,.42]){
      ctx.beginPath();ctx.ellipse(0,0,Math.min(W,H)*factor,Math.min(W,H)*factor*.42,-pitch,0,Math.PI*2);ctx.stroke();
    }
    ctx.restore();
    projected=nodes.map(project);
    const point=new Map(projected.map(n=>[n.id,n]));
    for(const e of edges){
      const a=point.get(e.source),b=point.get(e.target);
      const alpha=Math.max(.12,Math.min(.46,.25+(Math.max(a.depth,b.depth)/700)));
      ctx.beginPath();ctx.moveTo(a.px,a.py);ctx.lineTo(b.px,b.py);
      ctx.strokeStyle=`rgba(105,154,216,${alpha})`;
      ctx.lineWidth=Math.max(.7,Math.min(2.2,1+(Number(e.weight)||0)));
      ctx.stroke();
    }
    for(const n of [...projected].sort((a,b)=>a.depth-b.depth)){
      const active=n.id===hover;
      const color=n.id===seed.id?'#4f8cff':n.i<8?'#22d3a6':'#8da4c3';
      ctx.globalAlpha=Math.max(.55,Math.min(1,.79+n.depth/550));
      ctx.shadowColor=color;ctx.shadowBlur=active?22:n.id===seed.id?15:5;
      ctx.beginPath();ctx.arc(n.px,n.py,n.radius+(active?3:0),0,Math.PI*2);
      ctx.fillStyle=color;ctx.fill();ctx.shadowBlur=0;
      ctx.strokeStyle=active?'#fff':'#0a111e';ctx.lineWidth=active?2.5:1.5;ctx.stroke();
    }
    ctx.globalAlpha=1;
    const boxes=[];
    const candidates=[point.get(seed.id),...projected.filter(n=>n.id!==seed.id)
      .sort((a,b)=>b.depth-a.depth).slice(0,W<600?5:9)];
    for(const n of candidates){
      const label=n.label.length>18?n.label.slice(0,17)+'…':n.label;
      ctx.font=n.id===seed.id?'600 12px system-ui':'11px system-ui';
      const width=ctx.measureText(label).width+12;
      const x=Math.min(W-width-5,Math.max(5,n.px-width/2));
      const y=n.py+n.radius+6;
      const box={x,y,w:width,h:19};
      if(y+19>H-4 || boxes.some(b=>x<b.x+b.w+5 && x+width>b.x-5 && y<b.y+b.h+4 && y+19>b.y-4)) continue;
      boxes.push(box);
      ctx.fillStyle='rgba(9,17,30,.88)';ctx.fillRect(x,y,width,19);
      ctx.fillStyle=n.id===seed.id?'#f2f6ff':'#bfd0e9';
      ctx.fillText(label,x+6,y+13);
    }
  }
  function resize(){
    W=Math.max(320,host.clientWidth);H=Math.max(260,host.clientHeight);
    const dpr=Math.min(2,window.devicePixelRatio||1);
    canvas.width=Math.round(W*dpr);canvas.height=Math.round(H*dpr);
    ctx.setTransform(dpr,0,0,dpr,0,0);
    layout();draw();
  }
  function hit(e){
    const rect=canvas.getBoundingClientRect();
    const x=(e.clientX-rect.left)*W/rect.width,y=(e.clientY-rect.top)*H/rect.height;
    return [...projected].sort((a,b)=>b.depth-a.depth)
      .find(n=>Math.hypot(x-n.px,y-n.py)<=Math.max(14,n.radius+6));
  }
  function showTip(e,n){
    tip.hidden=!n;
    if(!n) return;
    tip.textContent=`${n.label}${n.id===seed.id?' · 种子游戏':''} · 点击查看详情`;
    const rect=canvas.getBoundingClientRect();
    tip.style.left=Math.min(rect.width-230,Math.max(8,e.clientX-rect.left+14))+'px';
    tip.style.top=Math.max(8,e.clientY-rect.top-42)+'px';
  }
  canvas.addEventListener('pointerdown',e=>{
    pressed={x:e.clientX,y:e.clientY,node:hit(e)};dragged=false;
    canvas.setPointerCapture(e.pointerId);
  });
  canvas.addEventListener('pointermove',e=>{
    if(pressed){
      const dx=e.clientX-pressed.x,dy=e.clientY-pressed.y;
      if(Math.abs(dx)+Math.abs(dy)>3) dragged=true;
      if(dragged){yaw+=dx*.006;pitch=Math.max(-1.3,Math.min(1.3,pitch+dy*.006));
        pressed.x=e.clientX;pressed.y=e.clientY;hover=null;showTip(e,null);draw();}
    }else{
      const n=hit(e);const next=n?.id||null;
      if(next!==hover){hover=next;draw();}
      showTip(e,n);canvas.style.cursor=n?'pointer':'grab';
    }
  });
  canvas.addEventListener('pointerup',e=>{
    if(pressed && !dragged && pressed.node && hit(e)?.id===pressed.node.id)
      openGameDetail(pressed.node.appid);
    pressed=null;
  });
  canvas.addEventListener('pointercancel',()=>{pressed=null;dragged=false;});
  canvas.addEventListener('pointerleave',e=>{if(!pressed){hover=null;showTip(e,null);draw();}});
  canvas.addEventListener('wheel',e=>{e.preventDefault();zoom=Math.max(.6,Math.min(2.3,zoom*(e.deltaY<0?1.1:.9)));draw();},{passive:false});
  canvas.addEventListener('dblclick',()=>{yaw=.38;pitch=-.16;zoom=1;draw();});
  canvas.addEventListener('keydown',e=>{
    if(e.key==='ArrowLeft'||e.key==='ArrowRight'){yaw+=(e.key==='ArrowLeft'?-1:1)*.15;e.preventDefault();draw();}
    if(e.key==='ArrowUp'||e.key==='ArrowDown'){pitch=Math.max(-1.3,Math.min(1.3,pitch+(e.key==='ArrowUp'?-1:1)*.15));e.preventDefault();draw();}
    if(e.key==='+'||e.key==='='){zoom=Math.min(2.3,zoom*1.1);draw();}
    if(e.key==='-'){zoom=Math.max(.6,zoom*.9);draw();}
  });
  if(window.ResizeObserver){
    const observer=new ResizeObserver(resize);observer.observe(host);
    host._graph3dCleanup=()=>observer.disconnect();
  }else{
    window.addEventListener('resize',resize);
    host._graph3dCleanup=()=>window.removeEventListener('resize',resize);
  }
  resize();
}

function drawGraph3D(graph){
  renderGraph3D(document.getElementById('graph'),graph.nodes,graph.edges);
}

function drawCommunityGraph3D(graph){
  const byId=new Set(graph.nodes.map(n=>n.id));
  const sorted=graph.edges.filter(e=>byId.has(e.source)&&byId.has(e.target))
    .sort((a,b)=>(Number(b.weight)||0)-(Number(a.weight)||0));
  const picked=[],connected=new Set([graph.nodes[0]?.id]),used=new Set();
  while(connected.size<graph.nodes.length){
    const edge=sorted.find(e=>connected.has(e.source)!==connected.has(e.target) &&
      !used.has([e.source,e.target].sort().join('|')));
    if(!edge) break;
    used.add([edge.source,edge.target].sort().join('|'));
    picked.push(edge);connected.add(edge.source);connected.add(edge.target);
  }
  for(const edge of sorted){
    if(picked.length>=Math.min(64,graph.nodes.length*2)) break;
    const key=[edge.source,edge.target].sort().join('|');
    if(!used.has(key)){used.add(key);picked.push(edge);}
  }
  renderGraph3D(document.getElementById('community-graph'),graph.nodes,picked);
  return picked.length;
}

let gameDetailRequest=0;
async function openGameDetail(appid){
  if(!/^\d+$/.test(String(appid))) return;
  const dialog=document.getElementById('game-detail-dialog');
  const box=document.getElementById('game-detail-content');
  const version=++gameDetailRequest;
  document.getElementById('game-detail-title').textContent='游戏详情';
  box.innerHTML='<div class="loading">正在加载游戏信息…</div>';
  if(!dialog.open) dialog.showModal();
  try{
    const j=await api(`/api/game/${appid}`);
    if(version!==gameDetailRequest||!dialog.open) return;
    const g=j.data;
    document.getElementById('game-detail-title').textContent=`《${g.name}》`;
    const tags=Array.isArray(g.tags_list)?g.tags_list:[];
    const genres=Array.isArray(g.genres_list)?g.genres_list:[];
    const price=g.price_usd==null?'价格未知':Number(g.price_usd)===0?'免费':`US$ ${Number(g.price_usd).toFixed(2)}`;
    box.innerHTML=`<p class="muted" style="margin-top:12px">Steam AppID ${esc(g.appid)} · ${esc(g.release_year||'年份未知')} · ${esc(price)}</p>
      <p class="muted" style="margin-top:8px">${esc(genres.join(' / ')||'类型未知')} · ${g.coop?'支持合作 · ':''}${g.multiplayer?'支持多人':''}</p>
      <p class="muted" style="margin-top:8px">开发商：${esc(g.developers||'未知')} · 历史采集好评率：${g.positive_rate==null?'未知':Math.round(g.positive_rate*100)+'%'}</p>
      <div class="tags" style="margin-top:12px">${tags.slice(0,15).map(t=>`<span class="tag">${esc(t)}</span>`).join('')}</div>
      <div class="row" style="margin-top:20px">
        <button type="button" class="btn" data-detail-recommend="${esc(g.appid)}">查看相似游戏推荐</button>
        <button type="button" class="btn ghost" data-detail-graph="${esc(g.appid)}">以此游戏展开图谱</button>
        <button type="button" class="review-trigger" data-review-appid="${esc(g.appid)}" data-review-name="${esc(g.name)}">查看真实玩家评论</button>
        <button type="button" class="epic-trigger" data-epic-appid="${esc(g.appid)}" data-epic-name="${esc(g.name)}">Epic 价格与评价</button>
        <a href="https://store.steampowered.com/app/${encodeURIComponent(g.appid)}/" target="_blank" rel="noopener noreferrer">Steam 商店页 ↗</a>
      </div>`;
  }catch(e){if(version===gameDetailRequest) box.innerHTML=`<div class="err">${esc(e.message)}</div>`;}
}

document.getElementById('game-detail-close').addEventListener('click',()=>document.getElementById('game-detail-dialog').close());
document.addEventListener('click',e=>{
  const game=e.target.closest('[data-graph-game]');
  if(game){openGameDetail(game.dataset.graphGame);return;}
  const rec=e.target.closest('[data-detail-recommend]');
  if(rec){
    document.getElementById('game-detail-dialog').close();
    document.querySelector('nav [data-view="rec"]').click();
    loadRec(rec.dataset.detailRecommend);
  }
  const graph=e.target.closest('[data-detail-graph]');
  if(graph){
    document.getElementById('game-detail-dialog').close();
    document.querySelector('nav [data-view="kg"]').click();
    loadGraph(graph.dataset.detailGraph);
    document.getElementById('graph').scrollIntoView({behavior:'smooth',block:'center'});
  }
});
