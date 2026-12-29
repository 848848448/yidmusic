import re
s=open('app.html').read()
def rep(a,b,cnt=1):
 global s
 assert a in s, a[:90]
 s=s.replace(a,b,cnt)

rep(".hrow{display:flex;gap:16px;overflow-x:auto;padding:4px 16px 6px;align-items:flex-start;scrollbar-width:none}",
".hrow{display:flex;flex-wrap:wrap;gap:18px 14px;padding:4px 16px 6px;align-items:flex-start}")
rep(".card{flex:0 0 156px;text-align:left;min-width:0}",".card{flex:0 0 calc(50% - 7px);text-align:left;min-width:0}")
rep(".card.wide{flex-basis:272px}",".card.wide{flex-basis:100%}")
rep(".acirc{flex:0 0 112px;text-align:center;min-width:0}",".acirc{flex:0 0 calc(33.333% - 10px);text-align:center;min-width:0}")
rep(".acirc img{width:112px;height:112px;border-radius:50%}",".acirc img{width:100%;aspect-ratio:1;height:auto;border-radius:50%}")
rep("main{padding:56px 0 148px;","main{padding:56px 0 170px;")
rep(" .card{flex-basis:190px}.card.wide{flex-basis:320px}",
" .hrow{flex-wrap:nowrap;overflow-x:auto}.card{flex-basis:190px}.card.wide{flex-basis:320px}.acirc{flex-basis:112px}.acirc img{width:112px;height:112px}")

helpers=r'''
/* weddings: separate, grouped per wedding, never mixed into singles */
const isWedding=s=>String(s.id).startsWith('Weddingst'+'odownload/')||(s.kind!=='video'&&/\bwedding\b|חתונה|chasuna|chassuna/i.test((s.name||'')+' '+(s.text||'')));
const singles=()=>SONGS.filter(s=>!isWedding(s));
const trackNo=s=>{const m=String(s.name).match(/^(\d+)\b/);return m?+m[1]:999};
function weddings(){const m=new Map();
 for(const s of SONGS.filter(isWedding)){const day=(s.date||'').slice(0,10);
  const k=s.artist+'|'+day;
  if(!m.has(k))m.set(k,{key:k,artist:s.artist,day,list:[],cover:s.cover,coverId:s.id});
  m.get(k).list.push(s)}
 return [...m.values()].map(w=>({...w,list:[...w.list].sort((a,b)=>trackNo(a)-trackNo(b)||(a.msg_id||0)-(b.msg_id||0)),
  name:w.artist+' Wedding'+(w.day?' • '+new Date(w.day+'T12:00').toLocaleDateString(undefined,{year:'numeric',month:'short',day:'numeric'}):'')}))
  .sort((a,b)=>(b.day||'').localeCompare(a.day||''))}
const weddingCard=w=>`<button class="card wide" data-act="weddingGo" data-v="${esc(w.key)}">
 <span class="thumb" style="display:block"><img loading="lazy" alt="" src="${esc(w.cover)}" onerror="this.onerror=null;this.src='/api/cover/${encodeURIComponent(w.coverId)}?v=3'"></span>
 <div class="t">${esc(w.name)}</div><div class="a">Wedding • ${w.list.length} tracks</div></button>`;
function weddingPage(key){const w=weddings().find(x=>x.key===key);if(!w)return toast('Wedding not found');
 view='wedding';nav();stopSamples();
 main.innerHTML=`<div class="backRow"><button class="tbtn" data-act="go" data-v="explore">${ic('back')}</button><span class="bt">Wedding</span></div>
 <div class="hero sq"><img alt="" src="${esc(w.cover)}"><h1>${esc(w.name)}</h1>
 <div class="meta">${w.list.length} tracks, in order</div>
 <div class="heroBtns"><button class="btnW" data-act="playList" data-ids="${esc(JSON.stringify(w.list.map(s=>s.id)))}">${ic('play')}Play wedding</button>
 <button class="btnG" data-act="shuffleList" data-ids="${esc(JSON.stringify(w.list.map(s=>s.id)))}">${ic('shuffle')}Shuffle</button></div></div>`
 +w.list.map(s=>row(s)).join('');window.scrollTo(0,0)}
const norm=x=>String(x||'').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f\u0591-\u05c7]/g,'').replace(/[^a-z0-9\u0590-\u05ff]+/g,' ').trim();
function matchScore(s,q){const toks=norm(q).split(' ').filter(Boolean);if(!toks.length)return 1;
 const name=norm(s.name),art=norm((s.artists||[]).join(' ')),all=name+' '+art+' '+norm(s.text);
 if(!toks.every(t=>all.includes(t)))return 0;
 return (name===norm(q)?100:0)+(name.startsWith(norm(q))?40:0)+(art.includes(norm(q))?30:0)+(name.includes(norm(q))?20:0)+toks.length}
let vokCache={};try{vokCache=JSON.parse(localStorage.getItem('ym_vok')||'{}')}catch(e){}
const promoRe=/discount|% off|\bsale\b|promo|tickets|festival|news|election|protest|police|gaza|trump|mayor/i;
const videoCand=()=>sorted(playable().filter(x=>x.hasVideo&&x.artist!=='YidMusic'&&!promoRe.test(x.name)&&vokCache[x.id]!==0));
async function probeVideos(list,limit){const out=[];let i=0;
 async function worker(){while(i<list.length&&out.length<limit){const s=list[i++];
   if(vokCache[s.id]===1){out.push(s);continue}
   try{const r=await fetch('/api/warm/'+encodeURIComponent(s.id));
     vokCache[s.id]=(r.status===204)?1:0}catch(e){vokCache[s.id]=0}
   if(vokCache[s.id]===1)out.push(s)}}
 await Promise.all([worker(),worker(),worker(),worker()]);
 try{localStorage.setItem('ym_vok',JSON.stringify(vokCache))}catch(e){}
 return sorted(out)}
function fillVideos(elId,limit,wide){const el=document.getElementById(elId);if(!el)return;
 probeVideos(videoCand().slice(0,80),limit).then(vids=>{const e2=document.getElementById(elId);if(!e2)return;
  e2.innerHTML=vids.length?vids.map(s=>card(s,wide)).join(''):'<p class="sub">No working videos yet — big videos are being made playable.</p>'})}
let curArtist=null,_autoT=0;
window.addEventListener('scroll',()=>{const now=Date.now();if(now-_autoT<900)return;
 if(!['home','explore','library','search','artist'].includes(view))return;
 if(document.documentElement.scrollHeight-window.scrollY-window.innerHeight>700)return;
 _autoT=now;const y=window.scrollY;
 for(const k of ['new','again','quick','arts','vids','weds','exNew','exAll','exWeds','charts','libSongs','libAlb','libArts','libWeds','search','artistSongs'])moreOpen[k]=(moreOpen[k]||0)+1;
 if(view==='search')results();else if(view==='artist'){if(curArtist)artistPage(curArtist,true)}
 else ({home,explore,library}[view]||home)();
 requestAnimationFrame(()=>window.scrollTo(0,y))},{passive:true});
'''
rep("function go(v){",helpers+"function go(v){")

s=s.replace("const p=playable(),hist=","const p=playable().filter(x=>!isWedding(x)),hist=")
s=s.replace("sorted(SONGS).slice(0,L('new',12))","sorted(singles()).slice(0,L('new',12))")
s=s.replace("function moodList(m){if(m==='All')return sorted(SONGS);","function moodList(m){if(m==='All')return sorted(singles());")
s=s.replace("return sorted(SONGS.filter(s=>kw.some","return sorted(singles().filter(s=>kw.some")
s=s.replace("sorted(SONGS).slice(0,ML('exNew',20))","sorted(singles()).slice(0,ML('exNew',20))")
s=s.replace("sorted(SONGS).slice(0,ML('exAll',40))","sorted(singles()).slice(0,ML('exAll',40))")
s=s.replace("(libSort==='A-Z'?[...SONGS].sort((a,b)=>a.name.localeCompare(b.name)):sorted(SONGS))",
"(libSort==='A-Z'?[...singles()].sort((a,b)=>a.name.localeCompare(b.name)):sorted(singles()))")
s=s.replace("function albums(){const m=new Map();for(const s of SONGS){","function albums(){const m=new Map();for(const s of singles()){")

rep(""" +sec('Recommended music videos','Watch the music video',
    `<div class="hrow">${sorted(p.filter(x=>x.hasVideo)).slice(0,L('vids',8)).map(s=>card(s,true)).join('')}</div>`,['moreSec','vids']);""",
""" +sec('Weddings','Each wedding separate, all its tracks together',
    `<div class="hrow">${weddings().slice(0,L('weds',6)).map(weddingCard).join('')||'<p class="sub">Weddings are being copied.</p>'}</div>`,['moreSec','weds'])
 +sec('Recommended music videos','Only videos that really play',
    `<div class="hrow" id="homeVids"><p class="sub">Checking videos…</p></div>`);
 fillVideos('homeVids',ML('vids',8),true);""")

s=s.replace("chips(['New releases','Charts','Artists','Genres','Moods'],exploreTab,'exploreTab')",
"chips(['New releases','Weddings','Charts','Artists','Genres','Moods'],exploreTab,'exploreTab')")
rep(" else if(exploreTab==='Charts')",
""" else if(exploreTab==='Weddings')body=sec('Weddings','Each wedding separate — not mixed with singles',
   `<div class="hrow">${weddings().slice(0,ML('exWeds',20)).map(weddingCard).join('')||'<p class="sub">Weddings are being copied.</p>'}</div>`,['moreSec','exWeds']);
 else if(exploreTab==='Charts')""")
s=s.replace("`<div class=\"hrow\">${sorted(playable().filter(x=>x.hasVideo)).slice(0,12).map(s=>card(s,true)).join('')}</div>`",
"`<div class=\"hrow\" id=\"exVids\"><p class=\"sub\">Checking videos…</p></div>`")
rep("  +chips(['New releases','Weddings','Charts','Artists','Genres','Moods'],exploreTab,'exploreTab')+body;\n}",
"  +chips(['New releases','Weddings','Charts','Artists','Genres','Moods'],exploreTab,'exploreTab')+body;\n fillVideos('exVids',12,true);\n}")

s=s.replace("chips(['Playlists','Songs','Albums','Artists','Downloads'],libTab,'libTab')",
"chips(['Playlists','Songs','Weddings','Albums','Artists','Downloads'],libTab,'libTab')")
rep(" }else if(libTab==='Albums')",
""" }else if(libTab==='Weddings')body=`<div class="hrow">${weddings().slice(0,ML('libWeds',20)).map(weddingCard).join('')||'<p class="sub">Weddings are being copied.</p>'}</div>`;
 else if(libTab==='Albums')""")

s=s.replace("function artistPage(name){\n const list=artistSongs(name);",
"function artistPage(name,keepScroll){\n curArtist=name;const all=artistSongs(name);const list=all.filter(s=>!isWedding(s));")
s=s.replace("const a=allArtists().find(x=>x.name===name),vids=list.filter(s=>s.playable);",
"const a=allArtists().find(x=>x.name===name),vids=list.filter(s=>s.hasVideo&&vokCache[s.id]!==0&&!promoRe.test(s.name));")
rep(" +(vids.length?sec('Music videos','',`<div class=\"hrow\">${vids.slice(0,12).map(s=>card(s,true)).join('')}</div>`):'')",
" +(weddings().filter(w=>w.artist===name).length?sec('Weddings','His weddings, each one separate',`<div class=\"hrow\">${weddings().filter(w=>w.artist===name).map(weddingCard).join('')}</div>`):'')\n +(vids.length?sec('Music videos','Only videos that really play',`<div class=\"hrow\" id=\"artVids\"><p class=\"sub\">Checking videos…</p></div>`):'')")
s=s.replace(" +sec('Fans also like','',artistCircles(allArtists().filter(x=>x.name!==name).slice(0,16)));\n window.scrollTo(0,0);",
" +sec('Fans also like','',artistCircles(allArtists().filter(x=>x.name!==name).slice(0,16)));\n if(vids.length)probeVideos(vids.slice(0,40),12).then(vs=>{const e=document.getElementById('artVids');if(e)e.innerHTML=vs.length?vs.map(s=>card(s,true)).join(''):'<p class=\"sub\">No working videos yet.</p>'});\n if(!keepScroll)window.scrollTo(0,0);")

rep("""function samples(){
 const p=sorted(playable().filter(x=>x.hasVideo&&x.artist!=='YidMusic'&&!/discount|% off|sale|promo|tickets|festival/i.test(x.name))).slice(0,40);""",
"""async function samples(){
 main.innerHTML='<div class="empty">Checking which videos really play…</div>';
 const p=await probeVideos(videoCand().slice(0,80),30);
 if(view!=='samples')return;""")

rep(""" const q=searchQ.trim().toLowerCase();
 let songs=sorted(q?SONGS.filter(s=>(s.name+' '+s.artists.join(' ')+' '+(s.text||'')).toLowerCase().includes(q)):SONGS);""",
""" const q=searchQ.trim().toLowerCase();
 let songs=q?singles().map(s=>[matchScore(s,q),s]).filter(x=>x[0]>0).sort((a,b)=>b[0]-a[0]||byDate(a[1],b[1])).map(x=>x[1]):sorted(singles());""")
s=s.replace("const arts=q?allArtists().filter(a=>a.name.toLowerCase().includes(q)):allArtists().slice(0,8);",
"const arts=q?allArtists().filter(a=>norm(a.name).includes(norm(q))||norm(q).split(' ').every(t=>norm(a.name).includes(t))):allArtists().slice(0,8);")
rep(" if(searchTab!=='Artists'&&searchTab!=='Playlists'&&searchTab!=='Albums')",
""" if(searchTab==='All'||searchTab==='Weddings'){const ws=weddings().filter(w=>!q||matchScore({name:w.name,artists:[w.artist],text:''},q)>0||w.list.some(s=>matchScore(s,q)>0));
  if(ws.length)h+=sec('Weddings','Each wedding separate',`<div class="hrow">${ws.slice(0,10).map(weddingCard).join('')}</div>`)}
 if(searchTab==='Videos'){h+=sec('Videos','Only videos that really play','<div class="hrow" id="searchVids"><p class="sub">Checking videos…</p></div>');
  box.innerHTML=h;probeVideos(songs.filter(s=>s.hasVideo&&!promoRe.test(s.name)).slice(0,60),30).then(vs=>{const e=document.getElementById('searchVids');if(e)e.innerHTML=vs.length?vs.map(s=>card(s,true)).join(''):empty('search','No working videos','Try another search.')});return}
 if(searchTab!=='Artists'&&searchTab!=='Playlists'&&searchTab!=='Albums'&&searchTab!=='Weddings')""")
s=s.replace("chips(['All','Songs','Videos','Artists','Albums','Playlists'],searchTab,'searchTab')",
"chips(['All','Songs','Videos','Weddings','Artists','Albums','Playlists'],searchTab,'searchTab')")
s=s.replace("const sug=[...new Set([...SONGS.filter(s=>s.name.toLowerCase().includes(q)).slice(0,4).map(s=>s.name),...allArtists().filter(a=>a.name.toLowerCase().includes(q)).slice(0,3).map(a=>a.name)])];",
"const sug=[...new Set([...singles().filter(s=>matchScore(s,q)>0).slice(0,4).map(s=>s.name),...allArtists().filter(a=>norm(a.name).includes(norm(q))).slice(0,3).map(a=>a.name),...weddings().filter(w=>norm(w.name).includes(norm(q))).slice(0,2).map(w=>w.name)])];")

rep("  case 'albumGo':","  case 'weddingGo':weddingPage(v);break;\n  case 'albumGo':")
s=s.replace("case 'genreGo':homeChip=MOODS[v]?v:'All';searchQ=MOODS[v]?'':v;MOODS[v]?go('home'):go('search');break;",
"case 'genreGo':if(v==='Weddings'){exploreTab='Weddings';go('explore')}else{homeChip=MOODS[v]?v:'All';searchQ=MOODS[v]?'':v;MOODS[v]?go('home'):go('search')}break;")
s=s.replace("case 'moreSec':moreOpen[v]=(moreOpen[v]||0)+1;({home,explore,library}[view]||home)();break;",
"case 'moreSec':{const y=window.scrollY;moreOpen[v]=(moreOpen[v]||0)+1;({home,explore,library}[view]||home)();requestAnimationFrame(()=>window.scrollTo(0,y));break}")

open('app.html','w').write(s)
print('patched',len(s))
