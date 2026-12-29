#!/usr/bin/env python3
"""Performance fix 2026-12-29: site froze, could not scroll up/down.
Root causes: (1) infinite-scroll handler rebuilt the WHOLE view innerHTML
every time he neared the bottom, with moreOpen multiplying every section
(24->96->168... cards/rows + all covers re-decoded), and that huge
moreOpen was saved/restored on refresh; (2) /api/songs 742KB re-downloaded
no-store every 30s and all 2070 songs re-cleaned/re-sorted (Date.parse per
comparison) before the unchanged-check; (3) byId linear scans, albums()/
weddings() recomputed per render/keystroke, search re-normalized every
song per keystroke; (4) artist/album imgs had no lazy loading; video
probing (80 warm fetches) re-ran on every Home render; (5) overflow-x
hidden on html/body + scroll-snap shelves fighting vertical scroll."""
import re, os
p=os.path.join(os.path.dirname(os.path.abspath(__file__)),'app.html'); h=open(p).read()
def rep(a,b,n=1):
    global h
    assert a in h, 'NOT FOUND: '+a[:120]
    h=h.replace(a,b,n)

# ---------- CSS: scroll must never fight the finger ----------
rep("html,body{overflow-x:hidden;","html,body{overflow-x:hidden;overflow-x:clip;")
rep(".chips{display:flex;gap:8px;overflow-x:auto;padding:12px 16px 4px;scroll-snap-type:x proximity;",
    ".chips{display:flex;gap:8px;overflow-x:auto;padding:12px 16px 4px;overscroll-behavior-x:contain;")
rep(".hrow{display:flex;flex-wrap:nowrap;overflow-x:auto;gap:16px;padding:2px 16px 6px;align-items:flex-start;scroll-snap-type:x proximity;scroll-padding-left:16px}",
    ".hrow{display:flex;flex-wrap:nowrap;overflow-x:auto;gap:16px;padding:2px 16px 6px;align-items:flex-start;overscroll-behavior-x:contain;-webkit-overflow-scrolling:touch}")
rep(".card{flex:0 0 152px;text-align:left;min-width:0;scroll-snap-align:start}",
    ".card{flex:0 0 152px;text-align:left;min-width:0;content-visibility:auto;contain-intrinsic-size:auto 232px}")
rep(".card.wide{flex-basis:272px}",".card.wide{flex-basis:272px;contain-intrinsic-size:auto 218px}")
rep(".acirc{flex:0 0 118px;text-align:center;min-width:0;scroll-snap-align:start}",
    ".acirc{flex:0 0 118px;text-align:center;min-width:0;content-visibility:auto;contain-intrinsic-size:auto 176px}")
rep(".qpwrap{display:flex;overflow-x:auto;scroll-snap-type:x mandatory;scroll-padding-left:16px;padding:0 16px;gap:24px}",
    ".qpwrap{display:flex;overflow-x:auto;overscroll-behavior-x:contain;padding:0 16px;gap:24px}")
rep(".qpage{flex:0 0 86%;scroll-snap-align:start;min-width:0}",".qpage{flex:0 0 86%;min-width:0}")
rep("#mini{position:fixed;left:0;right:0;bottom:60px;height:64px;background:#212121;z-index:59;display:none;align-items:center;gap:12px;padding:0 6px 0 8px;touch-action:pan-y;will-change:transform}",
    "#mini{position:fixed;left:0;right:0;bottom:60px;height:64px;background:#212121;z-index:59;display:none;align-items:center;gap:12px;padding:0 6px 0 8px;touch-action:pan-y}")
rep("#player{position:fixed;inset:0;background:#000;z-index:70;display:none;overflow-y:auto;padding-bottom:48px;overscroll-behavior:contain;will-change:transform}",
    "#player{position:fixed;inset:0;background:#000;z-index:70;display:none;overflow-y:auto;padding-bottom:48px;overscroll-behavior:contain;-webkit-overflow-scrolling:touch}")
rep(".row.qrow{touch-action:pan-y;will-change:transform}",".row.qrow{touch-action:pan-y}")
rep("#sheet{will-change:transform}#sheet .grab","#sheet .grab")
rep("main{padding:56px 0 150px;","main{padding:56px 0 150px;-webkit-overflow-scrolling:touch;")

# ---------- More can never run away ----------
rep("let moreOpen={};const ML=(k,n)=>moreOpen[k]?n*(1+moreOpen[k]*3):n;",
    "let moreOpen={};const ML=(k,n)=>Math.min(n+(moreOpen[k]||0)*n,96);/* capped: More adds one page, never thousands */")

# ---------- saveState: lighter, less often while scrolling ----------
rep("const q0=Math.max(0,qi-20),qSave=queue.slice(q0,qi+280);",
    "const q0=Math.max(0,qi-5),qSave=queue.slice(q0,qi+100);")
rep("window.addEventListener('scroll',()=>{const n=Date.now();if(n-_scrollSaveT>600){_scrollSaveT=n;saveState()}},{passive:true});",
    "window.addEventListener('scroll',()=>{const n=Date.now();if(n-_scrollSaveT>2500){_scrollSaveT=n;saveState()}},{passive:true});")
# never restore a giant expanded page
rep("moreOpen=st.moreOpen||{};","moreOpen={};/* expanded sections are not restored: a huge page froze scrolling */")

# ---------- precompute per-song fields once in clean() ----------
rep(""" return{...s,name:t.slice(0,90),artists:arts,artist:arts[0],text:noSrcText(s.text),""",
    """ const nm=t.slice(0,90),tx=noSrcText(s.text);
 return{...s,name:nm,artists:arts,artist:arts[0],text:tx,_ts:Date.parse(s.date)||0,
  _nn:norm0(nm),_na:norm0(arts.join(' ')),_nx:norm0(tx),""")
rep("const noLinks=x=>",
    "const norm0=x=>String(x||'').toLowerCase().normalize('NFD').replace(/[\\u0300-\\u036f\\u0591-\\u05c7]/g,'').replace(/[^a-z0-9\\u0590-\\u05ff]+/g,' ').trim();\nconst noLinks=x=>")
rep("const byDate=(a,b)=>((Date.parse(b.date)||0)-(Date.parse(a.date)||0))||((b.added||0)-(a.added||0));",
    "const byDate=(a,b)=>((b._ts||0)-(a._ts||0))||((b.added||0)-(a.added||0));")
rep("const fmtDate=s=>{if(!s.date)return'';",
    "const fmtDate=s=>{if(s._fmt!==undefined)return s._fmt;if(!s.date)return s._fmt='';")
rep("const t=d.toLocaleTimeString(undefined,{hour:'numeric',minute:'2-digit'});if(diff===0)return'Today '+t;if(diff===1)return'Yesterday '+t;return d.toLocaleDateString(undefined,{year:'numeric',month:'short',day:'numeric'})};",
    "const t=d.toLocaleTimeString(undefined,{hour:'numeric',minute:'2-digit'});return s._fmt=(diff===0?'Today '+t:diff===1?'Yesterday '+t:d.toLocaleDateString(undefined,{year:'numeric',month:'short',day:'numeric'}))};")

# ---------- caches + O(1) byId ----------
rep("let _sortedCache=null,_playCache=null,_artCache=null;",
    "let _sortedCache=null,_playCache=null,_artCache=null,_byIdMap=null,_albCache=null,_wedCache=null,_singCache=null,_newCache=null,_songCache=null,_vidList=null;\n"
    "function invalidateCaches(){_sortedCache=_playCache=_artCache=_albCache=_wedCache=_singCache=_newCache=_songCache=_vidList=null;_byIdMap=new Map(SONGS.map(s=>[s.id,s]))}")
rep("const byId=id=>SONGS.find(s=>s.id===id);",
    "const byId=id=>_byIdMap?_byIdMap.get(id):SONGS.find(s=>s.id===id);")
rep("const singles=()=>SONGS.filter(s=>!isWedding(s));",
    "const singles=()=>_singCache||(_singCache=SONGS.filter(s=>!isWedding(s)));")
rep("const songSingles=()=>playable().filter(s=>!isWedding(s)&&s.kind!=='video');",
    "const songSingles=()=>_songCache||(_songCache=playable().filter(s=>!isWedding(s)&&s.kind!=='video'));")
rep("const newSingles=()=>playable().filter(s=>!isWedding(s));",
    "const newSingles=()=>_newCache||(_newCache=playable().filter(s=>!isWedding(s)));")
rep("function weddings(){const m=new Map();",
    "function weddings(){if(_wedCache)return _wedCache;const m=new Map();")
rep(""" return [...m.values()].map(w=>({...w,list:[...w.list].sort((a,b)=>trackNo(a)-trackNo(b)||(a.msg_id||0)-(b.msg_id||0)),
  name:(w.cap&&/wedding|חתונה/i.test(w.cap)?noLinks(w.cap):w.artist+' Wedding')+(w.day?' • '+new Date(w.day+'T12:00').toLocaleDateString(undefined,{year:'numeric',month:'short',day:'numeric'}):'')}))
  .sort((a,b)=>(b.day||'').localeCompare(a.day||''))}""",
    """ return _wedCache=[...m.values()].map(w=>({...w,list:[...w.list].sort((a,b)=>trackNo(a)-trackNo(b)||(a.msg_id||0)-(b.msg_id||0)),
  name:(w.cap&&/wedding|חתונה/i.test(w.cap)?noLinks(w.cap):w.artist+' Wedding')+(w.day?' • '+new Date(w.day+'T12:00').toLocaleDateString(undefined,{year:'numeric',month:'short',day:'numeric'}):'')}))
  .sort((a,b)=>(b.day||'').localeCompare(a.day||''))}""")
rep("function albums(){const m=new Map();",
    "function albums(){if(_albCache)return _albCache;const m=new Map();")
rep(" return [...m.values()].filter(a=>a.list.length>=3).sort((a,b)=>b.list.length-a.list.length)}",
    " return _albCache=[...m.values()].filter(a=>a.list.length>=3).sort((a,b)=>b.list.length-a.list.length)}")
rep("const artistSongs=n=>sorted(SONGS.filter(s=>s.artists.includes(n)));",
    "const artistSongs=n=>{const a=allArtists().find(x=>x.name===n);return a?a.list:sorted(SONGS.filter(s=>s.artists.includes(n)))};")

# ---------- search: cached norms + debounce ----------
rep("""function matchScore(s,q){const toks=norm(q).split(' ').filter(Boolean);if(!toks.length)return 1;
 const name=norm(s.name),art=norm((s.artists||[]).join(' ')),all=name+' '+art+' '+norm(s.text);
 if(!toks.every(t=>all.includes(t)))return 0;
 return (name===norm(q)?100:0)+(name.startsWith(norm(q))?40:0)+(art.includes(norm(q))?30:0)+(name.includes(norm(q))?20:0)+toks.length}""",
    """function matchScore(s,q){const nq=norm(q),toks=nq.split(' ').filter(Boolean);if(!toks.length)return 1;
 const name=s._nn||norm(s.name),art=s._na||'',all=name+' '+art+' '+(s._nx||'');
 if(!toks.every(t=>all.includes(t)))return 0;
 return (name===nq?100:0)+(name.startsWith(nq)?40:0)+(art.includes(nq)?30:0)+(name.includes(nq)?20:0)+toks.length}""")
rep(" inp.oninput=()=>{searchQ=inp.value;saveState();results();",
    " let _searchT=0;inp.oninput=()=>{searchQ=inp.value;clearTimeout(_searchT);_searchT=setTimeout(()=>{saveState();results()},160);")

# ---------- lazy images everywhere ----------
h=h.replace('<img alt="" src="${esc(a.cover)}" onerror=','<img loading="lazy" decoding="async" alt="" src="${esc(a.cover)}" onerror=')
h=h.replace('<img alt="" src="${esc(a.cover)}" style="border-radius:50%" onerror=','<img loading="lazy" decoding="async" alt="" src="${esc(a.cover)}" style="border-radius:50%" onerror=')
h=h.replace('<span class="thumb" style="display:block"><img alt="" src="${esc(a.cover)}"></span>',
            '<span class="thumb" style="display:block"><img loading="lazy" decoding="async" alt="" src="${esc(a.cover)}"></span>')
h=h.replace('<div class="row" data-act="albumGo" data-v="${esc(a.name)}" role="button"><img alt="" src="${esc(a.cover)}">',
            '<div class="row" data-act="albumGo" data-v="${esc(a.name)}" role="button"><img loading="lazy" decoding="async" alt="" src="${esc(a.cover)}">')
h=h.replace('<img class="round" alt="" src="${esc(a.cover)}">','<img class="round" loading="lazy" decoding="async" alt="" src="${esc(a.cover)}">')
h=h.replace('<img loading="lazy" alt="" src="${esc(w.cover)}"','<img loading="lazy" decoding="async" alt="" src="${esc(w.cover)}"')

# ---------- smaller first paint ----------
for a,b in [
 ("sorted(p).slice(0,L('new',24))","sorted(p).slice(0,L('new',14))"),
 ("for(let i=0;i<mix.length&&qp.length<5;i+=4)","for(let i=0;i<mix.length&&qp.length<4;i+=4)"),
 ("(hist.length?hist:sorted(p)).slice(0,L('again',16))","(hist.length?hist:sorted(p)).slice(0,L('again',12))"),
 ("justAdded.slice(0,L('just',12))","justAdded.slice(0,L('just',10))"),
 ("artistCircles(arts.slice(0,L('arts',24)))","artistCircles(arts.slice(0,L('arts',14)))"),
 ("weddings().slice(0,L('weds',12))","weddings().slice(0,L('weds',10))"),
 ("because.slice(0,16)","because.slice(0,12)"),
 ("forgotten.slice(0,16)","forgotten.slice(0,12)"),
 ("sorted(newSingles()).slice(0,ML('exNew',20))","sorted(newSingles()).slice(0,ML('exNew',14))"),
 ("sorted(songSingles()).slice(0,ML('exAll',40))","sorted(songSingles()).slice(0,ML('exAll',30))"),
 ("sorted(songSingles()).slice(0,ML('charts',60))","sorted(songSingles()).slice(0,ML('charts',30))"),
 ("arts.slice(0,ML('exArts',60))","arts.slice(0,ML('exArts',30))"),
 ("ML('libAlb',60)","ML('libAlb',30)"),("ML('libSongs',60)","ML('libSongs',30)"),
 ("ML('libArts',80)","ML('libArts',40)"),("ML('artistSongs',60)","ML('artistSongs',30)"),
 ("songs.slice(0,ML('search',50))","songs.slice(0,ML('search',30))"),
 ("songs.length>ML('search',50)","songs.length>ML('search',30)"),
]:
    rep(a,b)

# ---------- video probing: once per session, not every render ----------
rep("""function fillVideos(elId,limit,wide){const el=document.getElementById(elId);if(!el)return;
 probeVideos(videoCand().slice(0,80),limit).then(vids=>{const e2=document.getElementById(elId);if(!e2)return;
  e2.innerHTML=vids.length?vids.map(s=>card(s,wide)).join(''):'<p class="sub">No working videos yet — big videos are being made playable.</p>'})}""",
    """function fillVideos(elId,limit,wide){const el=document.getElementById(elId);if(!el)return;
 const show=vids=>{const e2=document.getElementById(elId);if(!e2)return;
  e2.innerHTML=vids.length?vids.slice(0,limit).map(s=>card(s,wide)).join(''):'<p class="sub">No working videos yet — big videos are being made playable.</p>'};
 if(_vidList){show(_vidList);return}
 probeVideos(videoCand().slice(0,40),12).then(vids=>{_vidList=vids;show(vids)})}""")

# ---------- infinite scroll: APPEND only, never rebuild the page ----------
old_scroll="""let curArtist=null,_autoT=0;
window.addEventListener('scroll',()=>{const now=Date.now();if(now-_autoT<900)return;
 if(!['home','explore','library','search','artist'].includes(view))return;
 if(document.documentElement.scrollHeight-window.scrollY-window.innerHeight>700)return;
 _autoT=now;const y=window.scrollY;
 for(const k of ['new','again','quick','arts','vids','weds','exNew','exAll','exWeds','charts','libSongs','libAlb','libArts','libWeds','search','artistSongs'])moreOpen[k]=(moreOpen[k]||0)+1;
 if(view==='search')results();else if(view==='artist'){if(curArtist)artistPage(curArtist,true)}
 else ({home,explore,library}[view]||home)();
 requestAnimationFrame(()=>window.scrollTo(0,y))},{passive:true});"""
new_scroll="""let curArtist=null,_autoT=0,_feedSig='',_feedOff=0;
/* Scrolling down APPENDS the next songs at the bottom. It never rebuilds
   the page (that froze the phone and lost his place). */
window.addEventListener('scroll',()=>{const now=Date.now();if(now-_autoT<350)return;
 if(!['home','explore','library','artist'].includes(view))return;
 if($('#player').style.display==='block'||$('#sheet').style.display==='block')return;
 if(document.documentElement.scrollHeight-window.scrollY-window.innerHeight>900)return;
 _autoT=now;
 const sig=view+'|'+exploreTab+'|'+libTab+'|'+(curArtist||'')+'|'+SONGS.length;
 if(sig!==_feedSig){_feedSig=sig;_feedOff=0;
  const old=document.getElementById('feedMore');if(old)old.remove()}
 let pool;
 if(view==='artist'&&curArtist)pool=artistSongs(curArtist).filter(s=>!isWedding(s)&&s.kind!=='video');
 else if(view==='library'&&libTab==='Weddings')return;
 else pool=sorted(songSingles());
 const startAt=view==='home'?10:30;
 const chunk=pool.slice(startAt+_feedOff,startAt+_feedOff+20);
 if(!chunk.length)return;
 _feedOff+=chunk.length;
 let box=document.getElementById('feedMore');
 if(!box){box=document.createElement('section');box.className='blk';box.id='feedMore';
  box.innerHTML='<h1 class="sec">More songs</h1><div id="feedRows"></div>';main.appendChild(box)}
 document.getElementById('feedRows').insertAdjacentHTML('beforeend',chunk.map(s=>row(s)).join(''));
},{passive:true});"""
rep(old_scroll,new_scroll)

# ---------- poll: ETag revalidation, unchanged = no work, 60s ----------
rep("""function applySongs(d,first){
 const list=sorted(d.map(clean).filter(x=>x.playable));
 const sig=list.length+':'+(list[0]?list[0].id:'');
 if(!first&&sig===songsSig)return false;
 songsSig=sig;SONGS=list;_sortedCache=_playCache=_artCache=null;nav();""",
    """function applySongs(d,first){
 if(!Array.isArray(d))return false;
 const sig=d.length+':'+(d[0]?d[0].id:'')+':'+(d[d.length-1]?d[d.length-1].id:'');
 if(!first&&sig===songsSig)return false;/* unchanged: no re-clean, no re-render */
 songsSig=sig;
 SONGS=sorted(d.map(clean).filter(x=>x.playable));invalidateCaches();nav();""")
rep(" fetch('/api/songs',{cache:'no-store'}).then(r=>{if(!r.ok)throw new Error(r.status);return r.json()})",
    " fetch('/api/songs').then(r=>{if(r.status===304)return null;if(!r.ok)throw new Error(r.status);return r.json()})")
rep(" .then(d=>applySongs(d,first))"," .then(d=>{if(d)applySongs(d,first)})")
rep("setInterval(()=>{if(!document.hidden)load(false)},30000);",
    "setInterval(()=>{if(!document.hidden&&$('#player').style.display!=='block')load(false)},60000);")

# ---------- long-press must not fire while scrolling ----------
rep(""" let lpT=null,lpEl=null;
 document.addEventListener('pointerdown',e=>{
  const el=e.target.closest&&e.target.closest('[data-act="play"][data-id]');
  if(!el||e.target.closest('.dots,.sample'))return;
  lpEl=el;clearTimeout(lpT);""",
    """ let lpT=null,lpEl=null,lpX=0,lpY=0;
 document.addEventListener('pointerdown',e=>{
  const el=e.target.closest&&e.target.closest('[data-act="play"][data-id]');
  if(!el||e.target.closest('.dots,.sample'))return;
  lpEl=el;lpX=e.clientX;lpY=e.clientY;clearTimeout(lpT);""")
rep(""" document.addEventListener('pointermove',e=>{
  if(lpEl&&Math.hypot(e.movementX||0,e.movementY||0)>14)lpClear()},{passive:true});""",
    """ document.addEventListener('pointermove',e=>{
  if(lpEl&&Math.hypot(e.clientX-lpX,e.clientY-lpY)>10)lpClear()},{passive:true});""")

open(p,'w').write(h); print('app.html patched',len(h))

# ---------- build.py: SW v23 + songs ETag revalidation ----------
p2=os.path.join(os.path.dirname(os.path.abspath(__file__)),'build.py'); b=open(p2).read()
def repb(a,bb):
    global b
    assert a in b,'BUILD NOT FOUND: '+a[:120]
    b=b.replace(a,bb,1)
repb('const C="yidmusic-shell-v22"','const C="yidmusic-shell-v23"')
repb(''' if(u.pathname==="/api/songs"){e.respondWith(fetch(e.request).then(r=>{const cp=r.clone();caches.open(C).then(c=>c.put(e.request,cp));return r}).catch(()=>caches.match(e.request)))}''',
     ''' if(u.pathname==="/api/songs"){e.respondWith(fetch(e.request).then(r=>{if(r.ok){const cp=r.clone();caches.open(C).then(c=>c.put(e.request,cp))}return r}).catch(()=>caches.match(e.request)))}''')
repb('''   if(req.headers.get("if-none-match")===etag)return new Response(null,{status:304,headers:{etag,"cache-control":"no-store"}});
   return Response.json(list,{headers:{etag,"cache-control":"no-store"}});}''',
     '''   if(req.headers.get("if-none-match")===etag)return new Response(null,{status:304,headers:{etag,"cache-control":"private,no-cache"}});
   return Response.json(list,{headers:{etag,"cache-control":"private,no-cache"}});}''')
open(p2,'w').write(b); print('build.py patched')
