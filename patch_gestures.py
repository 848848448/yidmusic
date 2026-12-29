#!/usr/bin/env python3
"""SW v21: YT Music gestures everywhere + every issue from owner's video.
- swipe down player (drag follows finger) / tap chevron, swipe up mini to
  open, swipe mini left/right next/prev, swipe mini down dismiss
- swipe cover left/right next/prev with slide, double-tap seek/like
- swipe sheet down to close, edge-swipe back, long-press song = menu,
  queue row swipe-left remove, no browser long-press menu
- broken song auto-skips to next (never stuck toast), bad songs remembered
- artist parsed from "Title - Artist", non-music videos hidden everywhere,
  Because/Forgotten only real music, duplicate playlists merged
"""
import sys
h = open('app.html').read()
def rep(old, new, n=1):
    global h
    c = h.count(old)
    assert c == n, f"count {c} != {n} for: {old[:90]!r}"
    h = h.replace(old, new)

# ---------- CSS ----------
rep("*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}",
    "*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}\n"
    "body{-webkit-touch-callout:none;-webkit-user-select:none;user-select:none;overscroll-behavior-y:none}\n"
    "input,textarea{-webkit-user-select:text;user-select:text}\n"
    "img{-webkit-user-drag:none}")
rep("#mini{position:fixed;left:0;right:0;bottom:60px;height:64px;background:#212121;z-index:59;display:none;align-items:center;gap:12px;padding:0 6px 0 8px}",
    "#mini{position:fixed;left:0;right:0;bottom:60px;height:64px;background:#212121;z-index:59;display:none;align-items:center;gap:12px;padding:0 6px 0 8px;touch-action:pan-y;will-change:transform}")
rep("#player{position:fixed;inset:0;background:#000;z-index:70;display:none;overflow-y:auto;padding-bottom:48px}",
    "#player{position:fixed;inset:0;background:#000;z-index:70;display:none;overflow-y:auto;padding-bottom:48px;overscroll-behavior:contain;will-change:transform}\n"
    ".phead{touch-action:none}.phead .tbtn{width:48px;height:48px}\n"
    "#stage{touch-action:none}\n"
    "#seekHint{position:absolute;top:50%;transform:translateY(-50%);background:rgba(0,0,0,.65);color:#fff;border-radius:999px;padding:10px 16px;font-weight:700;font-size:15px;opacity:0;transition:opacity .25s;pointer-events:none;z-index:3}\n"
    ".row.qrow{touch-action:pan-y;will-change:transform}\n"
    "#sheet{will-change:transform}#sheet .grab{width:44px;height:5px;padding:6px 0;background-clip:content-box;touch-action:none}")
rep("#toast{position:fixed;bottom:150px;",
    "#toast{position:fixed;bottom:calc(138px + env(safe-area-inset-bottom));")
# account sheet head was clipped at top in video
rep(".shead{display:flex;gap:14px;align-items:center;padding:2px 20px 14px;",
    ".shead{display:flex;gap:14px;align-items:center;padding:8px 20px 14px;")
# chips/shelves: fade right edge so cut-off reads as swipeable, not broken
rep(".chips{display:flex;gap:8px;overflow-x:auto;padding:12px 16px 4px;scroll-snap-type:x proximity}",
    ".chips{display:flex;gap:8px;overflow-x:auto;padding:12px 16px 4px;scroll-snap-type:x proximity;"
    "-webkit-mask-image:linear-gradient(to right,#000 calc(100% - 28px),transparent);mask-image:linear-gradient(to right,#000 calc(100% - 28px),transparent)}")

# ---------- clean(): real artist from "Title - Artist" ----------
rep(""" let arts=(s.artists&&s.artists.length?s.artists:[a||'YidMusic'])""",
    """ let arts=(s.artists&&s.artists.length?s.artists:[a||'YidMusic']);
 /* "Regaim Achronim - Ohad Cohen": singer is in the title, not "YidMusic" */
 if(arts.length===1&&arts[0]==='YidMusic'&&!a&&t.includes(' - ')){
  const p=t.split(' - '),last=p[p.length-1].trim();
  if(last&&last.length>2&&last.length<45&&!/\\d{4}|wedding|חתונה/i.test(last)){arts=[last];t=p.slice(0,-1).join(' - ').trim()}}""")

# ---------- playable(): no non-music, no known-broken ----------
rep("const playable=()=>_playCache||(_playCache=SONGS.filter(s=>s.playable&&!disliked.has(s.id)&&!notInterested.has(s.id)&&!(settings.restricted&&s.kind==='video'&&s.artist==='YidMusic')&&!(s.kind==='video'&&/discount|% off|\\bsale\\b|promo|tickets|festival|\\bnews\\b|election|protest|police|gaza|trump|mayor/i.test(s.name))));",
    "const PROMO=/discount|% off|\\bsale\\b|promo|tickets|festival|\\bnews\\b|election|protest|police|gaza|trump|mayor|food for thought|chanukah discount/i;\n"
    "const realArtist=s=>s.artist&&s.artist!=='YidMusic';\n"
    "let badIds=new Set(store.get('bad',[]));\n"
    "const playable=()=>_playCache||(_playCache=SONGS.filter(s=>s.playable&&!badIds.has(s.id)&&!disliked.has(s.id)&&!notInterested.has(s.id)&&!(s.kind==='video'&&!realArtist(s))&&!(s.kind==='video'&&PROMO.test(s.name))));")
rep("const promoRe=/discount|% off|\\bsale\\b|promo|tickets|festival|news|election|protest|police|gaza|trump|mayor/i;",
    "const promoRe=PROMO;")

# ---------- toast: shorter, undo longer ----------
rep("toastT=setTimeout(()=>t.classList.remove('show'),2600);",
    "toastT=setTimeout(()=>t.classList.remove('show'),undo?4200:2200);")

# ---------- home: Because/Forgotten/Listen-again only real music ----------
rep(""" const p=playable().filter(x=>!isWedding(x)),hist=history.map(byId).filter(s=>s&&!isWedding(s)),arts=allArtists();""",
    """ const p=playable().filter(x=>!isWedding(x)),hist=history.map(byId).filter(s=>s&&!isWedding(s)&&!badIds.has(s.id)&&!(s.kind==='video'&&!realArtist(s))&&!PROMO.test(s.name)),arts=allArtists();""")
rep(""" const favArt=hist[0]?hist[0].artist:null;
 const because=favArt?p.filter(s=>s.artists.includes(favArt)&&!hist.some(x=>x.id===s.id)):[];
 const forgotten=sorted(p).slice(-24);""",
    """ const favSong=hist.find(realArtist),favArt=favSong?favSong.artist:null;
 const because=favArt?p.filter(s=>s.artists.includes(favArt)&&!hist.some(x=>x.id===s.id)):[];
 /* Forgotten favorites = his own older history, never random broken oldies */
 const forgotten=hist.slice(12).filter(realArtist);""")
rep(""" +sec('Forgotten favorites','',`<div class="hrow">${forgotten.slice(0,16).map(s=>card(s)).join('')}</div>`);""",
    """ +(forgotten.length>=4?sec('Forgotten favorites','',`<div class="hrow">${forgotten.slice(0,16).map(s=>card(s)).join('')}</div>`):'');""")

# ---------- player: seek hint element + auto-skip broken ----------
rep("""  <div id="bigplay" data-act="toggle"><span id="bigIcon">${ic('play')}</span></div>""",
    """  <div id="bigplay" data-act="toggle"><span id="bigIcon">${ic('play')}</span></div><div id="seekHint"></div>""")
rep(""" m.onerror=()=>{if(cur&&cur.playable)toast('This video could not load. Try next.')};""",
    """ m.onerror=()=>songFailed();""")

# start(): stall watchdog + reset fail counter on playing
rep("""  m.onplaying=()=>{updatePlay();warmNext();saveState()};""",
    """  clearTimeout(window._stallT);
  window._stallT=setTimeout(()=>{if(cur===s&&m.paused&&m.readyState<2&&!m.ended)songFailed()},14000);
  m.onplaying=()=>{clearTimeout(window._stallT);window._failN=0;updatePlay();warmNext();saveState()};""")
rep("""function playId(id){""",
    """/* A broken song never sits stuck: remember it, skip to the next one. */
function songFailed(){
 if(!cur||window._failing===cur.id)return;window._failing=cur.id;
 badIds.add(cur.id);store.set('bad',[...badIds].slice(-300));_playCache=null;
 window._failN=(window._failN||0)+1;
 const rest=queue.filter(s=>!badIds.has(s.id));
 if(rest.length&&window._failN<=6){toast("Couldn't play that one — playing next");
  queue=rest;qi=Math.min(qi,queue.length-1);
  start(queue[qi],$('#player').style.display==='block',{keepMode:true});}
 else{toast("Couldn't play that one");updatePlay()}
 setTimeout(()=>{window._failing=null},800);
}
function playId(id){""")
rep(""" const pool=isWedding(s)?(weddings().find(w=>w.list.some(x=>x.id===id))||{list:[s]}).list:sorted(newSingles());""",
    """ const pool=(isWedding(s)?(weddings().find(w=>w.list.some(x=>x.id===id))||{list:[s]}).list:sorted(newSingles())).filter(x=>x.id===id||!badIds.has(x.id));""")

# queue rows get qrow class for swipe-remove
rep("""function tabBody(){""", """function tabBody(){""")
rep("""     :empty('queue','Queue is empty','Play a song and more will line up here.'));""",
    """     :empty('queue','Queue is empty','Play a song and more will line up here.'));
  b.querySelectorAll('.row').forEach(r=>r.classList.add('qrow'));""")

# ---------- duplicate playlists merged on load ----------
rep("""buildPlayer();nav();""",
    """/* merge duplicate playlists (same name) so Library never shows twins */
(function(){const seen=new Map(),out=[];
 for(const p of playlists){const k=(p.name||'').trim().toLowerCase();
  if(seen.has(k)){const o=seen.get(k);o.ids=[...new Set([...o.ids,...(p.ids||[])])]}
  else{const c={name:p.name,ids:[...(p.ids||[])]};seen.set(k,c);out.push(c)}}
 if(out.length!==playlists.length){playlists=out;saveAll()}})();
buildPlayer();nav();initGestures();""")

# ---------- gestures module (insert before actions handler) ----------
gestures = r'''
<script>
/* ---------- YouTube Music gestures, everywhere they belong ----------
   Player: swipe down to minimize (drag follows the finger), swipe the
   cover left/right for next/previous, double-tap sides to seek (video)
   or like (song), tap chevron to exit. Mini-player: swipe up to open,
   left/right next/previous, down to dismiss. Sheets: swipe down to
   close. Any song: long-press opens its menu. Left-edge swipe: back.
   Queue row: swipe left to remove. Samples: double-tap to like. */
let _suppressClick=0;
document.addEventListener('click',e=>{
 if(Date.now()<_suppressClick){e.stopPropagation();e.preventDefault()}},true);
document.addEventListener('contextmenu',e=>{
 if(!e.target.closest('input,textarea'))e.preventDefault()});
function drag(el,opts){
 if(!el||el._drag)return;el._drag=1;
 let sx=0,sy=0,dx=0,dy=0,on=false,decided=null,t0=0;
 el.addEventListener('pointerdown',e=>{
  if(e.pointerType==='mouse'&&e.button!==0)return;
  if(opts.ignore&&e.target.closest(opts.ignore))return;
  if(opts.canStart&&!opts.canStart(e))return;
  sx=e.clientX;sy=e.clientY;dx=dy=0;on=true;decided=null;t0=Date.now();
 },{passive:true});
 el.addEventListener('pointermove',e=>{
  if(!on)return;dx=e.clientX-sx;dy=e.clientY-sy;
  if(!decided&&Math.hypot(dx,dy)>12)
   decided=Math.abs(dx)>Math.abs(dy)?'x':'y';
  if(decided&&opts.onMove)opts.onMove(dx,dy,decided,e);
 },{passive:true});
 const end=e=>{
  if(!on)return;on=false;
  const dt=Math.max(1,Date.now()-t0);
  if(decided&&opts.onEnd)opts.onEnd(dx,dy,decided,dx/dt,dy/dt);
  else if(opts.onTap)opts.onTap(e);
  dx=dy=0;decided=null;
 };
 el.addEventListener('pointerup',end,{passive:true});
 el.addEventListener('pointercancel',end,{passive:true});
}
function seekHint(txt,side){
 const h=$('#seekHint');if(!h)return;
 h.textContent=txt;
 h.style.left=side==='l'?'12%':side==='r'?'auto':'50%';
 h.style.right=side==='r'?'12%':'auto';
 h.style.transform=side==='c'?'translate(-50%,-50%)':'translateY(-50%)';
 h.style.opacity='1';clearTimeout(h._t);
 h._t=setTimeout(()=>h.style.opacity='0',650);
}
function slideStage(dir,fn){
 const st=$('#stage');if(!st){fn();return}
 st.style.transition='transform .18s ease,opacity .18s ease';
 st.style.transform=`translateX(${dir*-70}px)`;st.style.opacity='.25';
 setTimeout(()=>{fn();
  st.style.transition='none';st.style.transform=`translateX(${dir*70}px)`;
  requestAnimationFrame(()=>{st.style.transition='transform .22s ease,opacity .22s ease';
   st.style.transform='';st.style.opacity='';
   setTimeout(()=>{st.style.transition=''},240)});
 },185);
}
function initGestures(){
 const player=$('#player'),mini=$('#mini'),sheetEl=$('#sheet');
 /* --- player: drag down to minimize, cover swipe next/prev --- */
 let lastTap=0,lastTapX=0;
 drag(player,{
  ignore:'button,input,.tabs,#tabbody,.actions,.controls,.seek,.toggle',
  canStart:e=>player.scrollTop<=2||!!e.target.closest('#stage,.phead'),
  onMove:(dx,dy,axis)=>{
   if(axis==='y'&&dy>0&&player.scrollTop<=2){
    player.style.transition='none';
    player.style.transform=`translateY(${dy}px)`;
    player.style.opacity=String(Math.max(.55,1-dy/700));
   }else if(axis==='x'&&cur){
    const st=$('#stage');st.style.transition='none';
    st.style.transform=`translateX(${dx*.55}px)`;
    st.style.opacity=String(Math.max(.4,1-Math.abs(dx)/420));
   }},
  onEnd:(dx,dy,axis,vx,vy)=>{
   const st=$('#stage');
   if(axis==='y'&&dy>0){
    player.style.transition='transform .25s ease,opacity .25s ease';
    if(dy>110||vy>.55){_suppressClick=Date.now()+350;
     player.style.transform='translateY(100%)';player.style.opacity='0';
     setTimeout(()=>{closePlayer();player.style.transform='';player.style.opacity='';player.style.transition=''},250);
    }else{player.style.transform='';player.style.opacity='';
     setTimeout(()=>player.style.transition='',260)}
   }else if(axis==='x'&&Math.abs(dx)>64&&cur){
    _suppressClick=Date.now()+350;
    const dir=dx<0?1:-1;
    slideStage(dir,()=>dir>0?next():prev());
   }else{st.style.transition='transform .2s ease,opacity .2s ease';
    st.style.transform='';st.style.opacity='';
    setTimeout(()=>st.style.transition='',210)}
  },
  onTap:e=>{
   if(!e.target.closest('#stage')||!cur)return;
   const now=Date.now(),r=$('#stage').getBoundingClientRect();
   const rel=(e.clientX-r.left)/r.width;
   if(now-lastTap<330){
    _suppressClick=Date.now()+350;lastTap=0;
    const m=media();
    if(mode==='video'&&cur.hasVideo&&m&&m.duration){
     if(rel<.38){m.currentTime=Math.max(0,m.currentTime-10);seekHint('-10s','l')}
     else if(rel>.62){m.currentTime=Math.min(m.duration,m.currentTime+10);seekHint('+10s','r')}
     else toggle();
    }else{
     if(!liked.has(cur.id))like(cur.id);else refreshPlayerMeta();
     seekHint('♥ Liked','c');
    }
   }else lastTap=now;
  }});
 /* --- mini-player: up open, left/right next/prev, down dismiss --- */
 drag(mini,{
  ignore:'#miniPlay,#miniNext,#miniClose,#miniLike',
  onMove:(dx,dy,axis)=>{
   mini.style.transition='none';
   mini.style.transform=axis==='x'?`translateX(${dx}px)`:
    `translateY(${dy}px)`;
   mini.style.opacity=String(Math.max(.45,1-Math.max(Math.abs(dx),Math.abs(dy))/320));
  },
  onEnd:(dx,dy,axis,vx,vy)=>{
   mini.style.transition='transform .22s ease,opacity .22s ease';
   const reset=()=>{mini.style.transform='';mini.style.opacity='';
    setTimeout(()=>mini.style.transition='',230)};
   if(axis==='x'&&Math.abs(dx)>64){_suppressClick=Date.now()+350;
    mini.style.transform=`translateX(${dx<0?-110:110}%)`;mini.style.opacity='0';
    setTimeout(()=>{dx<0?next():prev();reset()},200);
   }else if(axis==='y'&&dy<-46){_suppressClick=Date.now()+350;reset();openPlayer()}
   else if(axis==='y'&&dy>56){_suppressClick=Date.now()+350;
    mini.style.transform='translateY(110%)';mini.style.opacity='0';
    setTimeout(()=>{const b=$('#miniClose');if(b)b.click();reset()},200);
   }else reset();
  }});
 /* --- sheet: swipe down to close --- */
 drag(sheetEl,{
  canStart:e=>sheetEl.scrollTop<=2||!!e.target.closest('.grab,.shead,h3'),
  ignore:'input,textarea',
  onMove:(dx,dy,axis)=>{
   if(axis==='y'&&dy>0&&sheetEl.scrollTop<=2){
    sheetEl.style.transition='none';
    sheetEl.style.transform=`translateY(${dy}px)`;}},
  onEnd:(dx,dy,axis,vx,vy)=>{
   sheetEl.style.transition='transform .22s ease';
   if(axis==='y'&&(dy>90||vy>.5)){_suppressClick=Date.now()+350;
    sheetEl.style.transform='translateY(105%)';
    setTimeout(()=>{closeSheet();sheetEl.style.transform='';sheetEl.style.transition=''},220);
   }else{sheetEl.style.transform='';
    setTimeout(()=>sheetEl.style.transition='',230)}
  }});
 /* --- long-press any song/card = its menu (like YouTube Music) --- */
 let lpT=null,lpEl=null;
 document.addEventListener('pointerdown',e=>{
  const el=e.target.closest&&e.target.closest('[data-act="play"][data-id]');
  if(!el||e.target.closest('.dots,.sample'))return;
  lpEl=el;clearTimeout(lpT);
  lpT=setTimeout(()=>{if(lpEl===el){_suppressClick=Date.now()+450;
   if(navigator.vibrate)navigator.vibrate(12);songMenu(el.dataset.id)}},520);
 },{passive:true});
 const lpClear=()=>{clearTimeout(lpT);lpEl=null};
 document.addEventListener('pointerup',lpClear,{passive:true});
 document.addEventListener('pointercancel',lpClear,{passive:true});
 document.addEventListener('pointermove',e=>{
  if(lpEl&&Math.hypot(e.movementX||0,e.movementY||0)>14)lpClear()},{passive:true});
 /* --- queue rows: swipe left to remove (delegated, rows re-render) --- */
 let qEl=null,qx=0,qdx=0;
 document.addEventListener('pointerdown',e=>{
  const r=e.target.closest&&e.target.closest('.row.qrow');
  qEl=r||null;qx=e.clientX;qdx=0;
 },{passive:true});
 document.addEventListener('pointermove',e=>{
  if(!qEl)return;qdx=e.clientX-qx;
  if(qdx<0){qEl.style.transition='none';
   qEl.style.transform=`translateX(${qdx}px)`;
   qEl.style.opacity=String(Math.max(.35,1+ qdx/260))}},{passive:true});
 document.addEventListener('pointerup',()=>{
  if(!qEl)return;const r=qEl;qEl=null;
  r.style.transition='transform .2s ease,opacity .2s ease';
  if(qdx<-90){_suppressClick=Date.now()+350;
   r.style.transform='translateX(-105%)';r.style.opacity='0';
   const btn=r.querySelector('[data-act="qRemove"]');
   setTimeout(()=>{if(btn)btn.click()},190);
  }else{r.style.transform='';r.style.opacity=''}
 },{passive:true});
 /* --- left-edge swipe back --- */
 let ex=null,ey=0;
 document.addEventListener('pointerdown',e=>{
  ex=(e.clientX<22&&e.pointerType!=='mouse')?e.clientX:null;ey=e.clientY;
 },{passive:true});
 document.addEventListener('pointerup',e=>{
  if(ex===null)return;const dx=e.clientX-ex,dy=Math.abs(e.clientY-ey);ex=null;
  if(dx>76&&dy<70){_suppressClick=Date.now()+350;
   if($('#sheet').style.display==='block')closeSheet();
   else if($('#player').style.display==='block')closePlayer();
   else if(['artist','list','wedding','search'].includes(view))go(view==='list'?'library':'home');
  }},{passive:true});
 /* --- samples: double-tap like --- */
 let sTap=0;
 document.addEventListener('pointerup',e=>{
  const s=e.target.closest&&e.target.closest('.sample');
  if(!s||e.target.closest('.rail'))return;
  const now=Date.now();
  if(now-sTap<330){const id=s.dataset.id;
   if(id&&!liked.has(id)){like(id);toast('Saved to Liked music')}}
  sTap=now;
 },{passive:true});
}
</script>
'''
rep("""<script>
/* ---------- actions (one delegated handler; no inline onclick quoting bugs) ---------- */""",
    gestures + """<script>
/* ---------- actions (one delegated handler; no inline onclick quoting bugs) ---------- */""")

open('app.html','w').write(h)
print('app.html patched', len(h))
