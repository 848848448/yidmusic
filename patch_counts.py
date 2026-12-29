#!/usr/bin/env python3
"""Real numbers everywhere + only the owner is admin.

Owner order 2026-12-29 00:51 EST: real numbers for every thing; only
the owner is the admin; at Weddings show how many WEDDINGS
there are, not each track counted as a wedding; same for albums and
everything else.

Canonical, disjoint counts (client and server use the same definitions):
  songs         = audio singles (not a wedding track, not a video)
  videos        = music-video singles (real singer, not promo/non-music)
  weddings      = distinct wedding groups (zip group, else singer+day)
  weddingTracks = tracks inside those weddings
  albums        = distinct album groups shown (singer+year, >=3 songs),
                  counted as albums, never as their tracks
  artists       = real singers (the "YidMusic" placeholder is not a singer)
Admin is derived from the email alone, everywhere, on every request:
stored roles, first-account, make-admin and the other owner emails no
longer grant admin to anyone else.
"""
import pathlib, shutil, os
D = pathlib.Path(os.path.dirname(os.path.abspath(__file__)))

def patch(name, pairs):
    p = D / name
    s = p.read_text()
    shutil.copy(p, str(p) + '.bak13')
    for old, new in pairs:
        n = s.count(old)
        if new in s:
            continue  # already applied
        assert n == 1, f'{name}: expected 1, got {n} for {old[:90]!r}'
        s = s.replace(old, new, 1)
    p.write_text(s)
    print(name, 'patched', len(pairs))

# ---------------------------------------------------------------- build.py
patch('build.py', [
    # SW bump so phones pick up the new counts
    ('const C="yidmusic-shell-v23"', 'const C="yidmusic-shell-v24"'),

    # --- one admin, by email alone ---
    ('''const OWNER_EMAILS=["yeshiva315"+"@gmail.com","avrumy"+"5872877"+"@gmail.com","avrumy500"+"@gmail.com"];''',
     '''/* ONLY this email is admin (owner order 2026-12-29). Role is derived
   from the email on every request, so a stored role, being the first
   account, or any other email can never make anyone else admin. */
const ADMIN_EMAIL="avrumy"+"5872877"+"@gmail.com";
const isAdminEmail=e=>String(e||"").trim().toLowerCase()===ADMIN_EMAIL;
const roleOf=u=>isAdminEmail(u&&u.email)?"admin":"user";'''),

    # normalize stored roles whenever auth is saved
    (''' const auth=JSON.parse(JSON.stringify(cur[i].auth||{users:[],settings:{}}));
 const out=await mutate(auth);''',
     ''' const auth=JSON.parse(JSON.stringify(cur[i].auth||{users:[],settings:{}}));
 const out=await mutate(auth);
 for(const x of auth.users||[])x.role=roleOf(x);'''),

    # currentUser: role from email, never from storage
    ('''  return (user&&!user.disabled)?{user,auth}:null;''',
     '''  if(user)user.role=roleOf(user);
  return (user&&!user.disabled)?{user,auth}:null;'''),
    ('''const pubUser=u=>u?{id:u.id,name:u.name,email:u.email,role:u.role||"user",''',
     '''const pubUser=u=>u?{id:u.id,name:u.name,email:u.email,role:roleOf(u),'''),

    # maintenance: only the one admin enters
    ('''   if(st.maintenance&&me.user.role!=="admin"&&u.pathname!=="/api/auth/me")''',
     '''   if(st.maintenance&&!isAdminEmail(me.user.email)&&u.pathname!=="/api/auth/me")'''),

    # sign-up: admin only for the one email; he can sign up even if closed
    ('''         if((auth.settings||{}).allowSignup===false&&auth.users.length){
           err="New accounts are closed right now.";return;}
         made={id:"u"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
           name,email,salt:hp.salt,hash:hp.hash,created:Date.now(),lastLogin:Date.now(),
           role:(!auth.users.length||OWNER_EMAILS.includes(email))?"admin":"user"};''',
     '''         if((auth.settings||{}).allowSignup===false&&!isAdminEmail(email)){
           err="New accounts are closed right now.";return;}
         made={id:"u"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
           name,email,salt:hp.salt,hash:hp.hash,created:Date.now(),lastLogin:Date.now(),
           role:isAdminEmail(email)?"admin":"user"};'''),

    # Google sign-up: same rule
    ('''           if((auth.settings||{}).allowSignup===false&&auth.users.length){
             err="closed";return;}
           x={id:"u"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
             name:gu.name||email.split("@")[0],email,created:Date.now(),
             role:(!auth.users.length||OWNER_EMAILS.includes(email))?"admin":"user"};''',
     '''           if((auth.settings||{}).allowSignup===false&&!isAdminEmail(email)){
             err="closed";return;}
           x={id:"u"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
             name:gu.name||email.split("@")[0],email,created:Date.now(),
             role:isAdminEmail(email)?"admin":"user"};'''),

    # admin endpoints: email check, not stored role
    ('''     if(cur.user.role!=="admin")return json({error:"admin only"},403);''',
     '''     if(!isAdminEmail(cur.user.email))return json({error:"admin only"},403);'''),

    # make/remove admin: nobody can be made admin
    ('''         if(body.action==="admin")x.role="admin";
         else if(body.action==="user"){
           if(x.id===cur.user.id){err="You cannot remove your own admin.";return;}
           x.role="user";}''',
     '''         if(body.action==="admin"||body.action==="user"){
           err="Only "+ADMIN_EMAIL+" is admin.";return;}'''),

    # --- canonical real counts, shared by status/artists/admin ---
    ('''export default{async fetch(req,env,ctx){''',
     '''/* ---------- real numbers: one definition for every count ----------
   songs = audio singles; videos = music-video singles; weddings =
   distinct wedding groups (never their tracks); albums = distinct
   album groups shown (never their tracks); artists = real singers. */
const PROMO_RE=/discount|% off|\\bsale\\b|promo|tickets|festival|\\bnews\\b|election|protest|police|gaza|trump|mayor|food for thought|chanukah discount/i;
const ALIAS={"Avraham Fried":"אברהם פריעד","Zanvil Weinberger":"זיינוויל וויינבערגער",
 "Moshe Klein":"משה קליין","Levy Falkowitz":"לוי פאלקאוויטש","Motti Steinmetz":"מאטי שטיינמענץ",
 "Mordechai Werdyger":"מרדכי ווערדיגער","Lipa Schmeltzer":"ליפא שמעלצער","Beri Weber":"בערי וועבער",
 "Shloime Gertner":"שלומי גערטנער","Dudi Kalish":"דודי קאליש","Avrumi Kalish":"אברמי קאליש",
 "Michoel Schnitzler":"מיכאל שניצלער","Yoeli Klein":"יואלי קליין","Shmueli Ungar":"שמואלי אונגאר",
 "Levy Falkowitz Meilech Braunstein The Shira":"לוי פאלקאוויטש"};
/* same singer parsing as app.html clean(), so server and phone agree */
function cleanArtists(x){
 let t=noLinks(String(x.title||"").replace(/🎧/g," ").replace(/📝.*$/s,"").replace(/Credit:.*$/s,""));
 let a="";
 const mm=String(x.text||"").match(/🎙\\s*#?([^\\s💿📀✍🎧]+(?:_[^\\s💿📀✍🎧]+)*)/);
 if(t.includes("•")){const p=t.split("•");a=p.slice(1).join("•").trim();t=p[0].trim();}
 if(mm&&!a)a=mm[1].replace(/_/g," ");
 let arts=(x.artists&&x.artists.length?x.artists:[a||"YidMusic"])
  .flatMap(v=>String(v).replace(/_/g," ").split(/\\s+(?:&|ft\\.?|feat\\.?|~|x)\\s+/i))
  .map(v=>v.trim().replace(/^הרב\\s+/,"")).filter(Boolean).map(v=>ALIAS[v]||v);
 arts=[...new Set(arts.map(noLinks).filter(Boolean))];
 if(!arts.length)arts=["YidMusic"];
 if(arts.length===1&&arts[0]==="YidMusic"&&!a&&t.includes(" - ")){
  const p=t.split(" - "),last=p[p.length-1].trim();
  if(last&&last.length>2&&last.length<45&&!/\\d{4}|wedding|חתונה/i.test(last))arts=[last];}
 return arts;}
const isWedItem=x=>String(x.id).startsWith("Weddingst"+"odownload/")||
 new RegExp("^Music"+"OnTime/\\\\d+-\\\\d+$").test(String(x.id));
function wedKey(x,arts){
 const m=String(x.id).match(/^(.+\\/\\d+)-\\d+$/);
 if(m)return "zip|"+m[1];
 return (arts&&arts[0]||"YidMusic")+"|"+String(x.date||"").slice(0,10);}
function realCounts(list){
 const items=list.filter(x=>(x.video||x.file_id)&&!String(x.id).startsWith("linkstogo/"));
 let songs=0,videos=0,weddingTracks=0;
 const wed=new Set(),artists=new Set(),alb=new Map();
 for(const x of items){
  const arts=cleanArtists(x);
  for(const a of arts)if(a!=="YidMusic")artists.add(a);
  if(isWedItem(x)){weddingTracks++;wed.add(wedKey(x,arts));continue;}
  if(x.kind==="video"){
   if(arts[0]!=="YidMusic"&&!PROMO_RE.test(cleanTitle(x.title)))videos++;
   continue;}
  songs++;
  if(arts[0]!=="YidMusic"){
   const y=x.date?new Date(x.date).getFullYear():"";
   const k=arts[0]+"|"+y;alb.set(k,(alb.get(k)||0)+1);}}
 let albums=0;for(const n of alb.values())if(n>=3)albums++;
 return{total:items.length,playable:items.length,songs,videos,
  weddings:wed.size,weddingTracks,albums,artists:artists.size,
  newest:items.length?[...items].sort((a,b)=>(Date.parse(b.date)||0)-(Date.parse(a.date)||0))[0].date:null};}

export default{async fetch(req,env,ctx){'''),

    # admin stats: real counts + derived admin count/roles
    ('''           admins:users.filter(x=>x.role==="admin").length,''',
     '''           admins:users.filter(x=>isAdminEmail(x.email)).length,'''),
    ('''           id:x.id,name:x.name,email:x.email,role:x.role||"user",''',
     '''           id:x.id,name:x.name,email:x.email,role:roleOf(x),'''),
    ('''         music:{songs:songs.length,
           audio:songs.filter(x=>x.kind!=="video").length,
           videos:songs.filter(x=>x.kind==="video").length,
           weddings:new Set(songs.filter(x=>String(x.id).startsWith("Weddingst"+"odownload/")||
             new RegExp("^Music"+"OnTime/\\\\d+-\\\\d+$").test(String(x.id)))
             .map(x=>(String(x.id).match(/^(.+\\/\\d+)-\\d+$/)||[])[1]||x.id)).size,
           weddingTracks:songs.filter(x=>String(x.id).startsWith("Weddingst"+"odownload/")||
             new RegExp("^Music"+"OnTime/\\\\d+-\\\\d+$").test(String(x.id))).length,
           artists:new Set(songs.flatMap(x=>x.artists&&x.artists.length?x.artists:["YidMusic"])).size,
           newest:songs.length?[...songs].sort((x,y)=>(Date.parse(y.date)||0)-(Date.parse(x.date)||0))[0].date:null}});}''',
     '''         music:realCounts(list)});}'''),

    # /api/artists: count = his songs; videos/weddings/albums separate
    (''' if(u.pathname==="/api/artists"){const m=new Map();for(const s of (await idx(env,false,ctx)).filter(x=>x.video||x.file_id))for(const a of (s.artists&&s.artists.length?s.artists:['YidMusic'])){if(!m.has(a))m.set(a,[]);m.get(a).push(s)}
   const out=[...m.entries()].map(([name,list])=>({name:noLinks(name)||"YidMusic",count:list.length,cover:"/api/cover/"+tok((list.find(s=>s.cover_file_id)||list[0]).id)+"?v=5",songs:[...list].sort(byDate).map(s=>tok(s.id))})).sort((x,y)=>y.count-x.count);
   return Response.json(out,{headers:{"cache-control":"public,max-age=300"}});}''',
     ''' if(u.pathname==="/api/artists"){const m=new Map();
   for(const s of (await idx(env,false,ctx)).filter(x=>(x.video||x.file_id)&&!String(x.id).startsWith("linkstogo/")))
    for(const a of cleanArtists(s)){if(a==="YidMusic")continue;if(!m.has(a))m.set(a,[]);m.get(a).push(s)}
   const out=[...m.entries()].map(([name,list])=>{
     const sg=list.filter(s=>!isWedItem(s)&&s.kind!=="video");
     const vd=list.filter(s=>!isWedItem(s)&&s.kind==="video"&&!PROMO_RE.test(cleanTitle(s.title)));
     const wt=list.filter(isWedItem);
     return{name,count:sg.length,songsCount:sg.length,videos:vd.length,
      weddings:new Set(wt.map(s=>wedKey(s,cleanArtists(s)))).size,weddingTracks:wt.length,
      total:list.length,
      cover:"/api/cover/"+tok((list.find(s=>s.cover_file_id)||list[0]).id)+"?v=5",
      songs:[...list].sort(byDate).map(s=>tok(s.id))};})
    .sort((x,y)=>y.count-x.count||y.total-x.total);
   return Response.json(out,{headers:{"cache-control":"public,max-age=300"}});}'''),

    # /api/status + /api/refresh: songs is real songs, total is everything
    (''' if(u.pathname==="/api/status"){const s=(await idx(env,false,ctx)).filter(x=>(x.video||x.file_id)&&!String(x.id).startsWith("linkstogo/"));return Response.json({ok:true,songs:s.length,playable:s.length,artists:new Set(s.flatMap(x=>x.artists&&x.artists.length?x.artists:['YidMusic'])).size,bot:!!env.BOT_TOKEN,library:!!env.CHANNEL_ID,storage:"yidmusic",kv:false,auto:true,autoChecked:AUTO.checked,autoFound:AUTO.items?AUTO.items.length:0,newest:s.length?[...s].sort(byDate)[0].date:null},{headers:{"cache-control":"no-store"}});}''',
     ''' if(u.pathname==="/api/status"){const c=realCounts(await idx(env,false,ctx));
   return Response.json({ok:true,...c,bot:!!env.BOT_TOKEN,library:!!env.CHANNEL_ID,
    storage:"yidmusic",kv:false,auto:true,autoChecked:AUTO.checked,
    autoFound:AUTO.items?AUTO.items.length:0},{headers:{"cache-control":"no-store"}});}'''),
    (''' if(u.pathname==="/api/refresh"){const s=(await idx(env,true,ctx)).filter(x=>x.video||x.file_id);
   return Response.json({ok:true,checked:AUTO.checked,found:AUTO.items?AUTO.items.length:0,songs:s.length,newest:s.length?[...s].sort(byDate)[0].date:null},{headers:{"cache-control":"no-store"}});}''',
     ''' if(u.pathname==="/api/refresh"){const c=realCounts(await idx(env,true,ctx));
   return Response.json({ok:true,checked:AUTO.checked,found:AUTO.items?AUTO.items.length:0,...c},
    {headers:{"cache-control":"no-store"}});}'''),
])

# ---------------------------------------------------------------- app.html
patch('app.html', [
    # real-count helpers + per-artist breakdown
    ('''function allArtists(){if(_artCache)return _artCache;const m=new Map();
 for(const s of SONGS)for(const a of s.artists){if(a==='YidMusic')continue;if(!m.has(a))m.set(a,[]);m.get(a).push(s)}
 _artCache=[...m.entries()].map(([name,list])=>({name,list:sorted(list),
  cover:(list.find(s=>s.artist_img&&s.artist_img_for===name)||{}).artist_img||(list.find(s=>s.playable&&s.cover&&!s.cover.startsWith('/api/cover'))||list.find(s=>s.cover&&!s.cover.startsWith('/api/cover'))||{}).cover||('/api/cover/'+encodeURIComponent(list[0].id)+'?v=5'),coverId:list[0].id,
  plays:list.filter(s=>s.playable).length}))
  .sort((x,y)=>y.list.length-x.list.length||x.name.localeCompare(y.name));return _artCache}''',
     '''const fmtN=n=>Number(n||0).toLocaleString();
const plural=(n,one,many)=>fmtN(n)+' '+(n===1?one:(many||one+'s'));
const wedKeyOf=s=>s.grp?('zip|'+s.grp):(s.artist+'|'+String(s.date||'').slice(0,10));
function allArtists(){if(_artCache)return _artCache;const m=new Map();
 for(const s of SONGS)for(const a of s.artists){if(a==='YidMusic')continue;if(!m.has(a))m.set(a,[]);m.get(a).push(s)}
 _artCache=[...m.entries()].map(([name,list])=>{
  const sg=list.filter(s=>!isWedding(s)&&s.kind!=='video');
  const vd=list.filter(s=>!isWedding(s)&&s.kind==='video'&&!PROMO.test(s.name));
  const wt=list.filter(isWedding);
  return{name,list:sorted(list),songs:sg.length,videos:vd.length,
   weddings:new Set(wt.map(wedKeyOf)).size,weddingTracks:wt.length,
   cover:(list.find(s=>s.artist_img&&s.artist_img_for===name)||{}).artist_img||(list.find(s=>s.playable&&s.cover&&!s.cover.startsWith('/api/cover'))||list.find(s=>s.cover&&!s.cover.startsWith('/api/cover'))||{}).cover||('/api/cover/'+encodeURIComponent(list[0].id)+'?v=5'),coverId:list[0].id,
   plays:list.filter(s=>s.playable).length}})
  .sort((x,y)=>y.songs-x.songs||y.list.length-x.list.length||x.name.localeCompare(y.name));return _artCache}
/* "12 songs" means 12 songs: videos and weddings are counted as
   themselves, never folded into the song number. */
function artistLabel(a){const p=[];
 if(a.songs)p.push(plural(a.songs,'song'));
 if(a.videos)p.push(plural(a.videos,'video'));
 if(a.weddings)p.push(plural(a.weddings,'wedding'));
 return p.join(' • ')||'0 songs'}
/* one real count for every thing on YidMusic, same definitions as server */
function catalogCounts(){
 const songs=SONGS.filter(s=>!isWedding(s)&&s.kind!=='video').length;
 const videos=SONGS.filter(s=>!isWedding(s)&&s.kind==='video'&&realArtist(s)&&!PROMO.test(s.name)).length;
 const weddingTracks=SONGS.filter(isWedding).length;
 return{total:SONGS.length,songs,videos,weddings:weddings().length,weddingTracks,
  albums:albums().length,artists:allArtists().length}}
const countsLine=()=>{const c=catalogCounts();
 return plural(c.songs,'song')+' • '+plural(c.videos,'video')+' • '+
  plural(c.weddings,'wedding')+' • '+plural(c.albums,'album')+' • '+
  plural(c.artists,'artist')};
/* a playlist/liked/history number counts only songs that are really here */
const realIds=ids=>[...new Set(ids||[])].filter(id=>byId(id)).length;'''),

    # artist circles: real songs/videos/weddings
    ('''<div class="a">${a.list.length} songs</div></button>`).join('')}</div>`;''',
     '''<div class="a">${artistLabel(a)}</div></button>`).join('')}</div>`;'''),

    # home section counts
    (''' +sec('New releases','',`<div class="hrow">${sorted(p).slice(0,L('new',14)).map(s=>card(s)).join('')}</div>`,['moreSec','new'])''',
     ''' +sec('New releases',plural(p.filter(s=>s.kind!=='video').length,'song')+' • '+plural(p.filter(s=>s.kind==='video').length,'video'),`<div class="hrow">${sorted(p).slice(0,L('new',14)).map(s=>card(s)).join('')}</div>`,['moreSec','new'])'''),
    (''' +(justAdded.length?sec('Just added','New on YidMusic',justAdded.slice(0,L('just',10)).map((s,i)=>row(s,{eager:i<8})).join(''),['moreSec','just']):'')
 +sec('Artists','',artistCircles(arts.slice(0,L('arts',14))),['moreSec','arts'])
 +sec('Weddings','Each wedding separate',`<div class="hrow">${weddings().slice(0,L('weds',10)).map(weddingCard).join('')||'<p class="sub">Weddings are being copied.</p>'}</div>`,['moreSec','weds'])''',
     ''' +(justAdded.length?sec('Just added',plural(justAdded.length,'new song','new songs and videos'),justAdded.slice(0,L('just',10)).map((s,i)=>row(s,{eager:i<8})).join(''),['moreSec','just']):'')
 +sec('Artists',plural(arts.length,'artist'),artistCircles(arts.slice(0,L('arts',14))),['moreSec','arts'])
 +sec('Weddings',plural(weddings().length,'wedding')+' • each wedding separate',`<div class="hrow">${weddings().slice(0,L('weds',10)).map(weddingCard).join('')||'<p class="sub">Weddings are being copied.</p>'}</div>`,['moreSec','weds'])'''),

    # explore counts
    (''' if(exploreTab==='New releases')body=sec('New releases','By date, newest first',`<div class="hrow">${sorted(newSingles()).slice(0,ML('exNew',14)).map(s=>card(s)).join('')}</div>`,['moreSec','exNew'])
   +sec('All songs, by date','',sorted(songSingles()).slice(0,ML('exAll',30)).map(s=>row(s)).join(''),['moreSec','exAll']);
 else if(exploreTab==='Weddings')body=sec('Weddings','Each wedding separate — not mixed with singles',''',
     ''' if(exploreTab==='New releases')body=sec('New releases',plural(songSingles().length,'song')+' • by date, newest first',`<div class="hrow">${sorted(newSingles()).slice(0,ML('exNew',14)).map(s=>card(s)).join('')}</div>`,['moreSec','exNew'])
   +sec('All songs, by date',plural(songSingles().length,'song'),sorted(songSingles()).slice(0,ML('exAll',30)).map(s=>row(s)).join(''),['moreSec','exAll']);
 else if(exploreTab==='Weddings')body=sec('Weddings',plural(weddings().length,'wedding')+' • each wedding separate — not mixed with singles','''),
    (''' else if(exploreTab==='Charts')body=sec('Top songs','Most songs by each singer, playable first',
   sorted(songSingles()).slice(0,ML('charts',30)).map(s=>row(s)).join('')||empty('chart','No playable songs yet',''))
   +sec('Top artists','',artistCircles(arts.slice(0,16)))''',
     ''' else if(exploreTab==='Charts')body=sec('Top songs',plural(songSingles().length,'song'),
   sorted(songSingles()).slice(0,ML('charts',30)).map(s=>row(s)).join('')||empty('chart','No playable songs yet',''))
   +sec('Top artists',plural(arts.length,'artist'),artistCircles(arts.slice(0,16)))'''),
    (''' else if(exploreTab==='Artists')body=sec('Artists','Every singer in one place',artistCircles(arts.slice(0,24)))''',
     ''' else if(exploreTab==='Artists')body=sec('Artists',plural(arts.length,'artist')+' • every singer in one place',artistCircles(arts.slice(0,24)))'''),
    ('''     <div class="m"><div class="t">${esc(a.name)}</div><div class="a">Artist • ${a.list.length} songs</div></div></div>`).join('');
 else if(exploreTab==='Genres')''',
     '''     <div class="m"><div class="t">${esc(a.name)}</div><div class="a">Artist • ${artistLabel(a)}</div></div></div>`).join('');
 else if(exploreTab==='Genres')'''),
    ('''   +sec('New albums','',`<div class="hrow">${albums().slice(0,12).map(a=>`<button class="card" data-act="albumGo" data-v="${esc(a.name)}"><span class="thumb" style="display:block"><img loading="lazy" decoding="async" alt="" src="${esc(a.cover)}"></span><div class="t">${esc(a.name)}</div><div class="a">Album • ${a.list.length} songs</div></button>`).join('')}</div>`);''',
     '''   +sec('New albums',plural(albums().length,'album'),`<div class="hrow">${albums().slice(0,12).map(a=>`<button class="card" data-act="albumGo" data-v="${esc(a.name)}"><span class="thumb" style="display:block"><img loading="lazy" decoding="async" alt="" src="${esc(a.cover)}"></span><div class="t">${esc(a.name)}</div><div class="a">Album • ${plural(a.list.length,'song')}</div></button>`).join('')}</div>`);'''),
    ('''     <div class="t">${m}</div><div class="a">${moodList(m).filter(x=>x.playable).length} playable</div></button>`}).join('')}</div>`);''',
     '''     <div class="t">${m}</div><div class="a">${plural(moodList(m).filter(x=>x.kind!=='video').length,'song')} • ${plural(moodList(m).filter(x=>x.kind==='video').length,'video')}</div></button>`}).join('')}</div>`);'''),

    # library: real playlist numbers, wedding/album/artist counts, header
    ('''  body=`<div class="row" data-act="openList" data-k="liked" role="button">${imgTag(like[0]||SONGS[0])}<div class="m"><div class="t">Liked music</div><div class="a">Playlist • ${like.length} songs</div></div></div>
   <div class="row" data-act="openList" data-k="downloads" role="button">${imgTag(dl[0]||SONGS[1]||SONGS[0])}<div class="m"><div class="t">Downloads</div><div class="a">${dl.length} songs on this phone</div></div></div>
   <div class="row" data-act="openList" data-k="history" role="button">${imgTag(hist[0]||SONGS[2]||SONGS[0])}<div class="m"><div class="t">History</div><div class="a">${hist.length} songs</div></div></div>''',
     '''  body=`<div class="row" data-act="openList" data-k="liked" role="button">${imgTag(like[0]||SONGS[0])}<div class="m"><div class="t">Liked music</div><div class="a">Playlist • ${plural(like.length,'song','songs and videos')}</div></div></div>
   <div class="row" data-act="openList" data-k="downloads" role="button">${imgTag(dl[0]||SONGS[1]||SONGS[0])}<div class="m"><div class="t">Downloads</div><div class="a">${plural(dl.length,'song','songs and videos')} on this phone</div></div></div>
   <div class="row" data-act="openList" data-k="history" role="button">${imgTag(hist[0]||SONGS[2]||SONGS[0])}<div class="m"><div class="t">History</div><div class="a">${plural(hist.length,'song','songs and videos')}</div></div></div>'''),
    ('''     <div class="m"><div class="t">${esc(p.name)}</div><div class="a">Playlist • ${p.ids.length} songs</div></div>
     <button class="dots" data-act="playlistMenu" data-i="${i}">${ic('dots')}</button></div>`).join('');
 }else if(libTab==='Weddings')body=`<div class="hrow">${weddings().slice(0,ML('libWeds',20)).map(weddingCard).join('')||'<p class="sub">Weddings are being copied.</p>'}</div>`;
 else if(libTab==='Albums')body=(libSort==='A-Z'?[...albums()].sort((a,b)=>a.name.localeCompare(b.name)):libSort==='Most songs'?[...albums()].sort((a,b)=>b.list.length-a.list.length):albums()).slice(0,ML('libAlb',30)).map(a=>`<div class="row" data-act="albumGo" data-v="${esc(a.name)}" role="button"><img loading="lazy" decoding="async" alt="" src="${esc(a.cover)}"><div class="m"><div class="t">${esc(a.name)}</div><div class="a">Album • ${a.list.length} songs</div></div></div>`).join('');
 else if(libTab==='Songs')body=sec('Your songs','By date, newest first',(libSort==='A-Z'?[...songSingles()].sort((a,b)=>a.name.localeCompare(b.name)):sorted(songSingles())).slice(0,ML('libSongs',30)).map(s=>row(s)).join(''),['moreSec','libSongs']);''',
     '''     <div class="m"><div class="t">${esc(p.name)}</div><div class="a">Playlist • ${plural(realIds(p.ids),'song','songs and videos')}</div></div>
     <button class="dots" data-act="playlistMenu" data-i="${i}">${ic('dots')}</button></div>`).join('');
 }else if(libTab==='Weddings')body=sec('Weddings',plural(weddings().length,'wedding')+' • '+plural(catalogCounts().weddingTracks,'track'),
   `<div class="hrow">${weddings().slice(0,ML('libWeds',20)).map(weddingCard).join('')||'<p class="sub">Weddings are being copied.</p>'}</div>`,['moreSec','libWeds']);
 else if(libTab==='Albums')body=sec('Albums',plural(albums().length,'album'),
   (libSort==='A-Z'?[...albums()].sort((a,b)=>a.name.localeCompare(b.name)):libSort==='Most songs'?[...albums()].sort((a,b)=>b.list.length-a.list.length):albums()).slice(0,ML('libAlb',30)).map(a=>`<div class="row" data-act="albumGo" data-v="${esc(a.name)}" role="button"><img loading="lazy" decoding="async" alt="" src="${esc(a.cover)}"><div class="m"><div class="t">${esc(a.name)}</div><div class="a">Album • ${plural(a.list.length,'song')}</div></div></div>`).join(''),['moreSec','libAlb']);
 else if(libTab==='Songs')body=sec('Your songs',plural(songSingles().length,'song')+' • by date, newest first',(libSort==='A-Z'?[...songSingles()].sort((a,b)=>a.name.localeCompare(b.name)):sorted(songSingles())).slice(0,ML('libSongs',30)).map(s=>row(s)).join(''),['moreSec','libSongs']);'''),
    ('''   <div class="a">Artist • ${a.list.length} songs${followed.has(a.name)?' • Following':''}</div></div></div>`).join('');''',
     '''   <div class="a">Artist • ${artistLabel(a)}${followed.has(a.name)?' • Following':''}</div></div></div>`).join('');'''),
    (''' main.innerHTML=`<div class="libhead"><div class="avatar">A</div><div>
   <div style="font-size:22px;font-weight:700">Avrumy</div><div style="color:var(--mut)">YidMusic • ${SONGS.length} songs</div></div></div>`''',
     ''' main.innerHTML=`<div class="libhead"><div class="avatar">${esc(((ME&&ME.name)||'A')[0].toUpperCase())}</div><div>
   <div style="font-size:22px;font-weight:700">${esc((ME&&ME.name)||'Avrumy')}</div><div style="color:var(--mut)">YidMusic • ${countsLine()}</div></div></div>`'''),

    # list page default number = tracks actually in the list
    (''' <div class="meta">${esc(sub||(list.length+' songs'))}</div>''',
     ''' <div class="meta">${esc(sub||plural(list.length,'track'))}</div>'''),

    # artist page breakdown
    (''' <div class="meta">${all.length} songs</div>''',
     ''' <div class="meta">${a?artistLabel(a):plural(list.length,'song')}${a&&albums().filter(x=>x.artist===name).length?' • '+plural(albums().filter(x=>x.artist===name).length,'album'):''}</div>'''),
    (''' +sec('Songs','All his songs, by date',list.slice(0,ML('artistSongs',30)).map(s=>row(s)).join('')+(list.length>ML('artistSongs',60)?'<button class="btnG" data-act="moreArtist" data-n="'+esc(name)+'">More</button>':''))''',
     ''' +sec('Songs',plural(list.length,'song')+' • all his songs, by date',list.slice(0,ML('artistSongs',30)).map(s=>row(s)).join('')+(list.length>ML('artistSongs',60)?'<button class="btnG" data-act="moreArtist" data-n="'+esc(name)+'">More</button>':''))'''),
    (''' +(weddings().filter(w=>w.artist===name).length?sec('Weddings','His weddings, each one separate',`<div class="hrow">${weddings().filter(w=>w.artist===name).map(weddingCard).join('')}</div>`):'')
 +(vids.length?sec('Music videos','Only videos that really play',`<div class="hrow" id="artVids"><p class="sub">Checking videos…</p></div>`):'')''',
     ''' +(weddings().filter(w=>w.artist===name).length?sec('Weddings',plural(weddings().filter(w=>w.artist===name).length,'wedding')+' • his weddings, each one separate',`<div class="hrow">${weddings().filter(w=>w.artist===name).map(weddingCard).join('')}</div>`):'')
 +(vids.length?sec('Music videos',plural(vids.length,'video')+' • only videos that really play',`<div class="hrow" id="artVids"><p class="sub">Checking videos…</p></div>`):'')'''),
    (''' +sec('About','',`<div style="padding:0 16px;line-height:1.65;color:#ddd">${esc(name)} — ${list.length} songs on YidMusic''',
     ''' +sec('About','',`<div style="padding:0 16px;line-height:1.65;color:#ddd">${esc(name)} — ${a?artistLabel(a):plural(list.length,'song')} on YidMusic'''),

    # search section counts + real playlist/artist/album numbers
    ('''  h+=sec('Artists','',arts.slice(0,10).map(a=>`<div class="row" data-act="artist" data-n="${esc(a.name)}" role="button">
   <img loading="lazy" decoding="async" alt="" src="${esc(a.cover)}" style="border-radius:50%" onerror="this.onerror=null;this.src='/api/cover/${encodeURIComponent(a.coverId)}?v=5'"><div class="m"><div class="t">${esc(a.name)}</div>
   <div class="a">Artist • ${a.list.length} songs</div></div></div>`).join(''));''',
     '''  h+=sec('Artists',plural(arts.length,'artist'),arts.slice(0,10).map(a=>`<div class="row" data-act="artist" data-n="${esc(a.name)}" role="button">
   <img loading="lazy" decoding="async" alt="" src="${esc(a.cover)}" style="border-radius:50%" onerror="this.onerror=null;this.src='/api/cover/${encodeURIComponent(a.coverId)}?v=5'"><div class="m"><div class="t">${esc(a.name)}</div>
   <div class="a">Artist • ${artistLabel(a)}</div></div></div>`).join(''));'''),
    ('''   :`<button class="topres" data-act="play" data-id="${esc(songs[0].id)}">${imgTag(songs[0])}<span><b style="font-size:20px">${esc(songs[0].name)}</b><div style="color:var(--mut)">${esc(songs[0].artist)}</div></span></button>`)''',
     '''   :`<button class="topres" data-act="play" data-id="${esc(songs[0].id)}">${imgTag(songs[0])}<span><b style="font-size:20px">${esc(songs[0].name)}</b><div style="color:var(--mut)">${esc(songs[0].artist)}</div></span></button>`)'''),
    ('''<div style="color:var(--mut)">Artist • ${a.list.length} songs</div>''',
     '''<div style="color:var(--mut)">Artist • ${artistLabel(a)}</div>'''),
    ('''  if(albs.length)h+=sec('Albums','',albs.map(a=>`<div class="row" data-act="albumGo" data-v="${esc(a.name)}" role="button"><img loading="lazy" decoding="async" alt="" src="${esc(a.cover)}"><div class="m"><div class="t">${esc(a.name)}</div><div class="a">Album • ${a.list.length} songs</div></div></div>`).join(''))}''',
     '''  if(albs.length)h+=sec('Albums',plural(albs.length,'album'),albs.map(a=>`<div class="row" data-act="albumGo" data-v="${esc(a.name)}" role="button"><img loading="lazy" decoding="async" alt="" src="${esc(a.cover)}"><div class="m"><div class="t">${esc(a.name)}</div><div class="a">Album • ${plural(a.list.length,'song')}</div></div></div>`).join(''))}'''),
    ('''  h+=sec('Playlists','',pls.map(p=>`<div class="row" data-act="openPlaylist" data-i="${p.i}" role="button">${imgTag(byId(p.ids[0])||SONGS[0])}
   <div class="m"><div class="t">${esc(p.name)}</div><div class="a">Playlist • ${p.ids.length} songs</div></div></div>`).join(''));''',
     '''  h+=sec('Playlists',plural(pls.length,'playlist'),pls.map(p=>`<div class="row" data-act="openPlaylist" data-i="${p.i}" role="button">${imgTag(byId(p.ids[0])||SONGS[0])}
   <div class="m"><div class="t">${esc(p.name)}</div><div class="a">Playlist • ${plural(realIds(p.ids),'song','songs and videos')}</div></div></div>`).join(''));'''),
    ('''  if(ws.length)h+=sec('Weddings','Each wedding separate',`<div class="hrow">${ws.slice(0,10).map(weddingCard).join('')}</div>`)}''',
     '''  if(ws.length)h+=sec('Weddings',plural(ws.length,'wedding')+' • each wedding separate',`<div class="hrow">${ws.slice(0,10).map(weddingCard).join('')}</div>`)}'''),
    ('''  h+=sec(q?'Songs':'Top results','',songs.slice(0,ML('search',30)).map(s=>row(s)).join('')''',
     '''  h+=sec(q?'Songs':'Top results',plural(songs.length,'song'),songs.slice(0,ML('search',30)).map(s=>row(s)).join('')'''),

    # queue + save-to-playlist numbers
    ('''  b.innerHTML=`<div class="qhead">Playing from queue • ${queue.length} songs''',
     '''  b.innerHTML=`<div class="qhead">Playing from queue • ${plural(queue.length,'track')}'''),
    ('''   <span>${esc(p.name)}<div class="mut">${p.ids.length} songs</div></span></button>`).join('')''',
     '''   <span>${esc(p.name)}<div class="mut">${plural(realIds(p.ids),'song','songs and videos')}</div></span></button>`).join('')'''),

    # settings/account/about numbers: only songs really here
    (''' +srow('download','Downloads','openList','data-k="downloads"',downloads.size+' songs on this phone')
 +srow('trash','Remove all downloads','clearDownloads','',downloads.size+' songs')''',
     ''' +srow('download','Downloads','openList','data-k="downloads"',plural(SONGS.filter(s=>downloads.has(s.id)).length,'song','songs and videos')+' on this phone')
 +srow('trash','Remove all downloads','clearDownloads','',plural(SONGS.filter(s=>downloads.has(s.id)).length,'song','songs and videos'))'''),
    (''' +srow('history','Clear history','clearHistory','',history.length+' songs')
 +srow('search','Clear search history','recentClear','',recent.length+' searches')
 +srow('close','Manage not interested','manageNI','',notInterested.size+' hidden')''',
     ''' +srow('history','Clear history','clearHistory','',plural(history.map(byId).filter(Boolean).length,'song','songs and videos'))
 +srow('search','Clear search history','recentClear','',plural(recent.length,'search','searches'))
 +srow('close','Manage not interested','manageNI','',plural([...notInterested].map(byId).filter(Boolean).length,'hidden song','hidden songs and videos'))'''),
    (''' +srow('note','About YidMusic','about','',SONGS.length+' songs • '+allArtists().length+' artists')''',
     ''' +srow('note','About YidMusic','about','',countsLine())'''),
    (''' +srow('up','Liked music','openList','data-k="liked"',liked.size+' songs')
 +srow('download','Downloads','openList','data-k="downloads"',downloads.size+' songs')
 +srow('history','History','openList','data-k="history"',history.length+' songs')''',
     ''' +srow('up','Liked music','openList','data-k="liked"',plural(SONGS.filter(s=>liked.has(s.id)).length,'song','songs and videos'))
 +srow('download','Downloads','openList','data-k="downloads"',plural(SONGS.filter(s=>downloads.has(s.id)).length,'song','songs and videos'))
 +srow('history','History','openList','data-k="history"',plural(history.map(byId).filter(Boolean).length,'song','songs and videos'))'''),

    # admin sheet: real tiles incl. albums; numbers formatted
    ('''   ${stat('Songs',m.songs)}${stat('Artists',m.artists)}${stat('Videos',m.videos)}
   ${stat('Weddings',m.weddings)}${stat('Wedding tracks',m.weddingTracks)}${stat('Audio',m.audio)}</div>''',
     '''   ${stat('Songs',fmtN(m.songs))}${stat('Videos',fmtN(m.videos))}${stat('Weddings',fmtN(m.weddings))}
   ${stat('Albums',fmtN(m.albums))}${stat('Artists',fmtN(m.artists))}${stat('Wedding tracks',fmtN(m.weddingTracks))}
   ${stat('Everything',fmtN(m.total))}</div>'''),
    ('''   ${stat('Signed up',u.total)}${stat('Today',u.today)}${stat('This week',u.week)}
   ${stat('This month',u.month)}${stat('With Google',u.google)}${stat('Admins',u.admins)}</div>''',
     '''   ${stat('Signed up',fmtN(u.total))}${stat('Today',fmtN(u.today))}${stat('This week',fmtN(u.week))}
   ${stat('This month',fmtN(u.month))}${stat('With Google',fmtN(u.google))}${stat('Admins',fmtN(u.admins))}</div>'''),

    # nobody can be made admin from the admin sheet
    ('''  case 'adminUser':{const uid=id,un=el.dataset.n;
    sheet(`<h3>${esc(un)}</h3>`
     +srow('check','Make admin','adminUserDo',`data-id="${esc(uid)}" data-v="admin"`)
     +srow('person','Remove admin','adminUserDo',`data-id="${esc(uid)}" data-v="user"`)
     +srow('close','Close account','adminUserDo',`data-id="${esc(uid)}" data-v="disable"`)''',
     '''  case 'adminUser':{const uid=id,un=el.dataset.n;
    sheet(`<h3>${esc(un)}</h3>`
     +srow('close','Close account','adminUserDo',`data-id="${esc(uid)}" data-v="disable"`)'''),

    # album page number
    ("""  case 'albumGo':{const a=albums().find(x=>x.name===v);if(a)listPage(a.name,a.list.map(s=>s.id),'Album • '+a.list.length+' songs');break}""",
     """  case 'albumGo':{const a=albums().find(x=>x.name===v);if(a)listPage(a.name,a.list.map(s=>s.id),'Album • '+plural(a.list.length,'song'));break}"""),

    # about sheet counts line
    ('''    ${SONGS.length} songs • ${allArtists().length} artists</div>`);break;''',
     '''    ${countsLine()}</div>`);break;'''),
])
print('done')
