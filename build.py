import json
seed=json.load(open('/home/hatch/workspace/yidmusic/seed.json'))
seed=[{k:(v[:160] if k=='text' else v) for k,v in i.items() if k not in ('channel','src')} for i in seed]
html=open('/home/hatch/workspace/yidmusic/app.html').read()
worker='''
const SEED=__SEED__;
const HTML=__HTML__;
// NO KV, NO D1. Storage design (owner order 2026-12-28: "מ'גייט נישט ניצן קיין KV"):
//  - Music files: our private Telegram channel "YidMusic Vault" (unlimited, free).
//  - Index (song list JSON): a pinned document message in that same vault channel.
//    Worker reads it via Bot API getChat -> pinned_message -> getFile.
//    /api/ingest merges new songs, uploads a fresh index document, pins it,
//    unpins the old one. Telegram is the only database.
//  - Speed: index cached in worker memory + Cache API (not KV) for 5 minutes,
//    so normal visitors never hit Telegram. Ingest refreshes the cache.
//  - Before bot secrets exist, the embedded SEED keeps the site live.
let MEM={t:0,data:null};let PINID=null;let TOKMAP={data:null,map:null};
const CACHE_KEY="https://yidmusic-index.internal/index.json";
async function tg(env,method,opts){const r=await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/${method}`,opts);return r.json();}
async function readPinned(env){
  if(!env.BOT_TOKEN||!env.CHANNEL_ID)return null;
  const chat=await tg(env,`getChat?chat_id=${encodeURIComponent(env.CHANNEL_ID)}`);
  const pin=chat&&chat.result&&chat.result.pinned_message;
  const doc=pin&&pin.document;
  if(!doc||!/index/.test(doc.file_name||""))return null;
  if(PINID===pin.message_id&&MEM.data)return{data:MEM.data,pinId:pin.message_id,unchanged:true};
  const f=await tg(env,`getFile?file_id=${encodeURIComponent(doc.file_id)}`);
  if(!f.ok)return null;
  const r=await fetch(`https://api.telegram.org/file/bot${env.BOT_TOKEN}/${f.result.file_path}`);
  if(!r.ok)return null;
  const data=await r.json();
  if(Array.isArray(data)&&data.length)PINID=pin.message_id;
  return Array.isArray(data)&&data.length?{data,pinId:pin.message_id}:null;
}
// AUTO-UPDATER (no secrets, no KV/D1, owner cannot copy api_hash/bot token):
// worker re-scrapes public Telegram previews t.me/s/<channel> every 15 min
// (memory + Cache API), merges newest playable posts over SEED/vault index,
// streams directly from Telegram CDN via /api/stream proxy. Source channel
// is never exposed in UI/API. Channels with preview disabled (protected
// content: Yiddish_Music_Playlist, ExpressMusicDrops at 2026-12-28 check)
// return 0 posts publicly; they are still polled so if preview opens, or
// vault copier later runs, new songs flow in with no code change.
const PREVIEW=["Yiddish_Music_Videos","YiddisheMusic","Yiddish_Music_Lyrics","Yiddish_Music_Playlist","ExpressMusicDrops","JewasityMusic","Weddingstodownload","MusicOnTime","YnMusic3","YnMusicGroup2","YnRemix","YiddisheMusic|danielrmusic4"];
let AUTO={t:0,items:null,checked:null,counts:{}};
const PREVIEW_KEY="https://yidmusic-index.internal/preview.json";
const SRCNAMES=/הערוץ הרשמי|Official Channel|Wedding Download Spot|MusicOnTime|Express ?Music ?Drops|Jewasity(?: ?Music)?|Yiddish Music (?:Lyrics|Playlist|Videos?)|YnMusic\d?|YnRemix|YiddisheMusic|danielrmusic\d?/gi;
function noLinks(x){return String(x||"").replace(/https?:\/\/\S+/gi," ").replace(/\\b[a-z0-9-]+\\.(?:com|net|org|io|app|me|ly)(?:\\/\\S*)?/gi," ").replace(/@[A-Za-z0-9_]{3,}/g," ").replace(SRCNAMES," ").replace(/\s+/g," ").trim();}
function cleanText(t){let s=String(t||"").split("\\n").filter(l=>!/uploaded by|telegram|\\bchannel\\b|join (our|the)|subscribe|follow us|credit:/i.test(l)).map(noLinks).filter(Boolean).join("\\n").trim();return s.length>40?s.slice(0,900):"";}
function cleanTitle(t){const s=noLinks(String(t||"").replace(/🎧/g," ").replace(/📝.*$/s,""));return s||"YidMusic";}
/* Opaque public id: the real id names the source channel, so it never
   leaves the worker. Same hash in app.html migrates saved likes/history. */
function tok(id){let h1=0xdeadbeef,h2=0x41c6ce57;const s=String(id);
 for(let i=0;i<s.length;i++){const c=s.charCodeAt(i);h1=Math.imul(h1^c,2654435761);h2=Math.imul(h2^c,1597334677)}
 h1=Math.imul(h1^(h1>>>16),2246822507)^Math.imul(h2^(h2>>>13),3266489909);
 h2=Math.imul(h2^(h2>>>16),2246822507)^Math.imul(h1^(h1>>>13),3266489909);
 return "s"+(h2>>>0).toString(16).padStart(8,"0")+(h1>>>0).toString(16).padStart(8,"0");}
function unesc(s){return String(s||"").replace(/&amp;/g,"&").replace(/&quot;/g,'"').replace(/&#39;|&apos;/g,"'").replace(/&lt;/g,"<").replace(/&gt;/g,">");}
function stripH(s){return unesc(String(s||"").replace(/<br\\s*\\/?>/gi,"\\n").replace(/<[^>]+>/g,"")).trim();}
function artistsOf(title,text){
  let m=String(text||"").match(/🎙\\s*#?([^\\s💿📀✍🎧]+(?:_[^\\s💿📀✍🎧]+)*)/);
  if(m)return [m[1].replace(/_/g," ")];
  if(String(title).includes("•")){let a=title.split("•")[1].split(/🎧|📝|Credit/)[0].trim();
    if(a)return a.split(/\\s+-\\s+|\\s*&\\s+|\\s+און\\s+/).map(x=>x.replace(/^(הרב|המנגן|הבדחן|החזן)\\s+/,"").trim()).filter(Boolean);}
  return ["YidMusic"];}
function parsePreview(page,uname){
  const out=[];const parts=String(page).split('data-post="').slice(1);
  for(const p of parts){
    const m=p.match(/^([^"/]+)\\/(\\d+)"/);if(!m)continue;
    const mid=+m[2];
    const tm=p.match(/tgme_widget_message_text[^>]*>([\\s\\S]*?)<\\/div>/);
    const text=tm?stripH(tm[1]):"";
    const vm=p.match(/<video[^>]+src="([^"]+)"/);
    const am=p.match(/<audio[^>]+src="([^"]+)"/);
    const video=vm?unesc(vm[1]):(am?unesc(am[1]):null);
    if(!video)continue; // playable only; lyrics-only items are not shown
    let cover=null;
    for(const pat of [/tgme_widget_message_video_thumb" style="background-image:url\\('([^']+)'\\)/,/tgme_widget_message_photo_wrap[^>]*style="[^"]*background-image:url\\('([^']+)'\\)/]){
      const cm=p.match(pat);if(cm&&!cm[1].includes("emoji")){cover=unesc(cm[1]);break;}}
    const dm=p.match(/datetime="([^"]+)"/);
    const title=(text.split("\\n")[0]||"YidMusic").slice(0,160);
    if(/Find the lyrics|Are you looking|join (our|the)|subscribe/i.test(title))continue;
    const artists=artistsOf(title,text);
    out.push({id:uname+"/"+mid,title,text:text.slice(0,900),video,cover,
      kind:am?"audio":"video",date:dm?dm[1]:null,msg_id:mid,artists,artist:artists[0]});
  }
  return out;}
async function freshPreview(force){
  if(!force&&AUTO.items&&Date.now()-AUTO.t<900000)return AUTO.items;
  if(!force){try{const c=await caches.default.match(PREVIEW_KEY);
    if(c){const d=await c.json();if(d&&d.items){AUTO={t:Date.now(),items:d.items,checked:d.checked,counts:d.counts||{}};return d.items;}}}catch(e){}}
  const counts={};let items=[];
  await Promise.all(PREVIEW.map(async uname=>{
    try{const ctl=new AbortController();const to=setTimeout(()=>ctl.abort(),8000);
      const r=await fetch("https://t.me/s/"+uname,{headers:{"user-agent":"Mozilla/5.0"},signal:ctl.signal});
      clearTimeout(to);
      const got=r.ok?parsePreview(await r.text(),uname):[];
      counts[uname]=got.length;items=items.concat(got);
    }catch(e){counts[uname]=0;}}));
  AUTO={t:Date.now(),items,checked:new Date().toISOString(),counts};
  try{await caches.default.put(PREVIEW_KEY,new Response(JSON.stringify(AUTO),{headers:{"content-type":"application/json","cache-control":"max-age=900"}}));}catch(e){}
  return items;}
function mergeIdx(base,fresh){
  const seedMap=new Map(SEED.map(x=>[x.id,x]));
  let merged=base.map(x=>{const sd=seedMap.get(x.id);if(!sd)return x;
    return {...x,artist:x.artist||sd.artist,artists:(x.artists&&x.artists.length)?x.artists:sd.artists,
      cover:x.cover||sd.cover,title:(x.title&&!/^\d+ \d+$/.test(x.title))?x.title:(sd.title||x.title)};});
  if(fresh&&fresh.length){const map=new Map(merged.map(x=>[x.id,x]));
    for(const it of fresh){const old=map.get(it.id)||{};
      map.set(it.id,{...old,...it,artists:(old.artists&&old.artists[0]!=="YidMusic")?old.artists:it.artists,
        artist:(old.artist&&old.artist!=="YidMusic")?old.artist:it.artist,
        cover:it.cover||old.cover,text:(old.text&&old.text.length>it.text.length)?old.text:it.text});}
    merged=[...map.values()];}
  return merged;}
async function cachedPreview(){
  if(AUTO.items)return AUTO.items;
  try{const c=await caches.default.match(PREVIEW_KEY);
    if(c){const d=await c.json();if(d&&d.items){AUTO={t:Date.now(),items:d.items,checked:d.checked,counts:d.counts||{}};return d.items;}}}catch(e){}
  return [];}
let REFRESHING=null;
async function refreshIdx(env,forcePreview){
  if(REFRESHING)return REFRESHING;
  REFRESHING=(async()=>{
    let base=null;
    try{const p=await readPinned(env);if(p)base=p.data;}catch(e){}
    if(base){try{await caches.default.put(CACHE_KEY,new Response(JSON.stringify(base),{headers:{"content-type":"application/json","cache-control":"max-age=3600"}}));}catch(e){}}
    else{try{const c=await caches.default.match(CACHE_KEY);if(c){const d=await c.json();if(d&&d.length)base=d;}}catch(e){}}
    if(!base)base=SEED;
    let fresh=[];try{fresh=await freshPreview(forcePreview);}catch(e){}
    const merged=mergeIdx(base,fresh);
    MEM={t:Date.now(),data:merged};
    return merged;
  })();
  try{return await REFRESHING;}finally{REFRESHING=null;}}
// Fast path (2026-12-28 slow-start fix): NEVER block a play/songs request on
// Telegram. Serve memory/Cache-API index immediately; refresh pinned index +
// preview scrape in the background (waitUntil) when older than 60s. Only a
// totally cold colo (no cache at all) or /api/refresh waits for Telegram.
async function idx(env,force,ctx){
  if(!force&&MEM.data){
    if(Date.now()-MEM.t>20000&&ctx)ctx.waitUntil(refreshIdx(env).catch(()=>{}));
    return MEM.data;}
  if(!force){
    try{const c=await caches.default.match(CACHE_KEY);
      if(c){const d=await c.json();
        if(d&&d.length){const merged=mergeIdx(d,await cachedPreview());
          MEM={t:Date.now(),data:merged};
          if(ctx)ctx.waitUntil(refreshIdx(env).catch(()=>{}));
          return merged;}}}catch(e){}
  }
  return refreshIdx(env,force);
}
// Bot getFile file_path cache: one less Telegram round-trip per play/seek.
// Telegram file links stay valid at least an hour; we keep 25 minutes and
// retry once with a fresh getFile if upstream rejects a cached path.
let FILEPATH=new Map();
async function filePath(env,fileId,ctx,fresh){
  const now=Date.now(),hit=FILEPATH.get(fileId);
  if(!fresh&&hit&&hit.exp>now)return hit.path;
  const key="https://yidmusic-index.internal/filepath/"+encodeURIComponent(fileId);
  if(!fresh){try{const c=await caches.default.match(key);
    if(c){const path=await c.text();if(path){FILEPATH.set(fileId,{path,exp:now+1500000});return path;}}}catch(e){}}
  const r=await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/getFile?file_id=${encodeURIComponent(fileId)}`);
  const j=await r.json().catch(()=>null);
  if(!j||!j.ok)return null;
  const path=j.result.file_path;
  FILEPATH.set(fileId,{path,exp:now+1500000});
  const put=caches.default.put(key,new Response(path,{headers:{"cache-control":"max-age=1500"}})).catch(()=>{});
  if(ctx)ctx.waitUntil(put);else await put;
  return path;}
const MIME={mp3:"audio/mpeg",m4a:"audio/mp4",aac:"audio/aac",ogg:"audio/ogg",oga:"audio/ogg",opus:"audio/opus",wav:"audio/wav",flac:"audio/flac",mp4:"video/mp4",mov:"video/quicktime",webm:"video/webm",mkv:"video/x-matroska"};
async function saveIndex(env,data){
  const old=await readPinned(env).catch(()=>null);
  const form=new FormData();
  form.append("chat_id",env.CHANNEL_ID);
  form.append("caption","YIDMUSIC_INDEX — do not delete, this pinned file is the song list");
  form.append("document",new Blob([JSON.stringify(data)],{type:"application/json"}),"yidmusic-index.json");
  const sent=await tg(env,"sendDocument",{method:"POST",body:form});
  if(!sent.ok)throw new Error("index upload failed");
  const mid=sent.result.message_id;
  await tg(env,`pinChatMessage?chat_id=${encodeURIComponent(env.CHANNEL_ID)}&message_id=${mid}&disable_notification=true`);
  if(old&&old.pinId&&old.pinId!==mid)
    await tg(env,`unpinChatMessage?chat_id=${encodeURIComponent(env.CHANNEL_ID)}&message_id=${old.pinId}`).catch(()=>{});
  MEM={t:Date.now(),data:mergeIdx(data,AUTO.items||[])};
  try{await caches.default.put(CACHE_KEY,new Response(JSON.stringify(data),{headers:{"content-type":"application/json","cache-control":"max-age=3600"}}));}catch(e){}
  return mid;
}

const ICON=`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512" rx="110" fill="#000"/><circle cx="256" cy="256" r="150" fill="#ff0033"/><path d="M215 175v162l135-81z" fill="#fff"/></svg>`;
const SW=`const C="yidmusic-shell-v21";self.addEventListener("install",e=>{self.skipWaiting()});
self.addEventListener("activate",e=>{e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k.startsWith("yidmusic-shell")&&k!==C).map(k=>caches.delete(k)))).then(()=>self.clients.claim()))});
self.addEventListener("fetch",e=>{const u=new URL(e.request.url);
 if(e.request.method!=="GET")return;
 if(u.pathname.startsWith("/api/cover/")||u.pathname.startsWith("/api/artist-img/")||u.pathname==="/icon.svg"){e.respondWith(caches.open(C).then(async c=>{const hit=await c.match(e.request);if(hit)return hit;const r=await fetch(e.request);if(r.ok)c.put(e.request,r.clone());return r}));return}
 if(u.pathname==="/api/songs"){e.respondWith(fetch(e.request).then(r=>{const cp=r.clone();caches.open(C).then(c=>c.put(e.request,cp));return r}).catch(()=>caches.match(e.request)))}else if(u.pathname==="/"){e.respondWith(caches.open(C).then(async c=>{const hit=await c.match(e.request);const net=fetch(e.request).then(r=>{if(r.ok)c.put(e.request,r.clone());return r}).catch(()=>hit);return hit||net}))}});`;
// Every song/artist gets a visible cover: real Telegram art when it exists,
// otherwise generated artwork (gradient + note + singer + title). Never black/blank.
function coverSVG(song,id){
 let title=(song&&(song.title||"").split("•")[0].replace(/🎧|📝.*$/gs,"").replace(/@\w+/g,"").trim())||"YidMusic";
 if(/^tagged[-_]/.test(title))title=title.replace(/^tagged[-_]\d+[-_]\d+[-_]/,"").replace(/[-_]/g," ");
 const artist=(song&&((song.artists&&song.artists[0])||song.artist))||"YidMusic";
 let h=0;const seedStr=String(artist)+String(id);for(let i=0;i<seedStr.length;i++)h=(h*31+seedStr.charCodeAt(i))>>>0;
 const pals=[["#ff0033","#7a0018"],["#7b61ff","#241254"],["#0ea5a4","#063f3e"],["#f59e0b","#6b2d00"],["#2563eb","#0a1e52"],["#db2777","#500724"],["#16a34a","#052e16"],["#9333ea","#2e1065"]];
 const [c1,c2]=pals[h%pals.length];
 const escX=x=>String(x).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
 const initial=escX([...artist][0]||"♪");
 return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 640">
 <defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${c1}"/><stop offset="1" stop-color="${c2}"/></linearGradient></defs>
 <rect width="640" height="640" fill="url(#g)"/>
 <circle cx="500" cy="120" r="210" fill="rgba(255,255,255,.14)"/><circle cx="90" cy="560" r="170" fill="rgba(0,0,0,.22)"/>
 <path d="M300 150v210.6a62 62 0 1 0 30 53.4V235h70v-85z" fill="rgba(255,255,255,.92)"/>
 <text x="48" y="520" font-family="Arial,sans-serif" font-size="54" font-weight="700" fill="#fff">${escX(title.slice(0,26))}</text>
 <text x="48" y="578" font-family="Arial,sans-serif" font-size="36" fill="rgba(255,255,255,.85)">${escX(artist.slice(0,30))}</text>
 <text x="540" y="600" font-family="Arial,sans-serif" font-size="64" font-weight="700" fill="rgba(255,255,255,.35)" text-anchor="middle">${initial}</text>
 </svg>`;
}
export default{async fetch(req,env,ctx){
 const u=new URL(req.url);
 if(u.pathname==="/icon.svg"){return new Response(ICON,{headers:{"content-type":"image/svg+xml","cache-control":"public,max-age=86400"}});}
 if(u.pathname==="/sw.js"){return new Response(SW,{headers:{"content-type":"application/javascript","cache-control":"no-cache"}});}
 if(u.pathname.startsWith("/api/cover/")){
   try{const hit=await caches.default.match(req);if(hit)return hit;}catch(e){}
   const id=decodeURIComponent(u.pathname.slice(11));
   const song=await findSong(env,id,ctx);
   if(song&&song.cover_file_id&&env.BOT_TOKEN){
     const path=await filePath(env,song.cover_file_id,ctx);
     if(path){const f=await fetch(`https://api.telegram.org/file/bot${env.BOT_TOKEN}/${path}`);
       if(f.ok){const resp=new Response(f.body,{headers:{"content-type":"image/jpeg","cache-control":"public,max-age=604800,immutable"}});
         if(ctx)ctx.waitUntil(caches.default.put(req,resp.clone()).catch(()=>{}));return resp;}}}
   if(song&&song.cover&&/^https:\/\//.test(song.cover)&&!String(song.cover).includes("emoji")){
     try{const f=await fetch(song.cover);
       if(f.ok){const resp=new Response(f.body,{headers:{"content-type":f.headers.get("content-type")||"image/jpeg","cache-control":"public,max-age=604800,immutable"}});
         if(ctx)ctx.waitUntil(caches.default.put(req,resp.clone()).catch(()=>{}));return resp;}}catch(e){}}
   const resp=new Response(coverSVG(song,id),{headers:{"content-type":"image/svg+xml","cache-control":"public,max-age=604800,immutable"}});
   if(ctx)ctx.waitUntil(caches.default.put(req,resp.clone()).catch(()=>{}));return resp;}
 if(u.pathname.startsWith("/api/artist-img/")){
   try{const hit=await caches.default.match(req);if(hit)return hit;}catch(e){}
   const id=decodeURIComponent(u.pathname.slice(16));
   const song=await findSong(env,id,ctx);
   if(song&&song.artist_img&&/^https:\/\//.test(song.artist_img)){
     try{const f=await fetch(song.artist_img);
       if(f.ok){const resp=new Response(f.body,{headers:{"content-type":f.headers.get("content-type")||"image/jpeg","cache-control":"public,max-age=604800,immutable"}});
         if(ctx)ctx.waitUntil(caches.default.put(req,resp.clone()).catch(()=>{}));return resp;}}catch(e){}}
   const resp=new Response(coverSVG(song,id),{headers:{"content-type":"image/svg+xml","cache-control":"public,max-age=604800,immutable"}});
   if(ctx)ctx.waitUntil(caches.default.put(req,resp.clone()).catch(()=>{}));return resp;}
 if(u.pathname==="/api/lyrics"){
   const id=u.searchParams.get("id")||"";const song=await findSong(env,id,ctx);
   if(!song)return Response.json({error:"not found"},{status:404});
   return Response.json({text:cleanText(song.text)},{headers:{"cache-control":"public,max-age=3600"}});}
 function byTok(list,id){if(TOKMAP.data!==list)TOKMAP={data:list,map:new Map(list.map(x=>[tok(x.id),x]))};return TOKMAP.map.get(id);}
 async function findSong(env,id,ctx){let list=await idx(env,false,ctx);
  let s=list.find(x=>x.id===id)||byTok(list,id);
  if(!s){list=await idx(env,true,ctx);s=list.find(x=>x.id===id)||byTok(list,id);}return s;}
 const byDate=(a,b)=>((Date.parse(b.date)||0)-(Date.parse(a.date)||0))||(((b.msg_id||+String(b.id).split("/").pop()||0))-((a.msg_id||+String(a.id).split("/").pop()||0)));
 if(u.pathname==="/api/songs"){const list=[...await idx(env,false,ctx)].filter(x=>(x.video||x.file_id)&&!String(x.id).startsWith("linkstogo/")).sort(byDate)
   .map(x=>({id:tok(x.id),title:cleanTitle(x.title),
     artist:noLinks(x.artist)||"YidMusic",
     artists:(x.artists&&x.artists.length?x.artists:[x.artist||"YidMusic"]).map(a=>noLinks(a)||"YidMusic"),
     artist_img:x.artist_img?"/api/artist-img/"+tok(x.id):null,artist_img_for:x.artist_img_for?noLinks(x.artist_img_for):null,
     kind:x.kind,date:x.date,added:x.added||null,playable:true,
     w:(String(x.id).startsWith("Weddingstodownload/")||/^MusicOnTime\/\d+-\d+$/.test(String(x.id)))?1:undefined,
     grp:(String(x.id).match(/^(.+\/\d+)-\d+$/)||[])[1]?tok("zip|"+String(x.id).match(/^(.+\/\d+)-\d+$/)[1]):undefined,
     cover:"/api/cover/"+tok(x.id)+"?v=5",
     text:cleanText(x.text)}));
   const etag='"'+list.length+'-'+(list[0]?list[0].id:'')+'"';
   if(req.headers.get("if-none-match")===etag)return new Response(null,{status:304,headers:{etag,"cache-control":"no-store"}});
   return Response.json(list,{headers:{etag,"cache-control":"no-store"}});}
 if(u.pathname==="/api/artists"){const m=new Map();for(const s of (await idx(env,false,ctx)).filter(x=>x.video||x.file_id))for(const a of (s.artists&&s.artists.length?s.artists:['YidMusic'])){if(!m.has(a))m.set(a,[]);m.get(a).push(s)}
   const out=[...m.entries()].map(([name,list])=>({name:noLinks(name)||"YidMusic",count:list.length,cover:"/api/cover/"+tok((list.find(s=>s.cover_file_id)||list[0]).id)+"?v=5",songs:[...list].sort(byDate).map(s=>tok(s.id))})).sort((x,y)=>y.count-x.count);
   return Response.json(out,{headers:{"cache-control":"public,max-age=300"}});}
 if(u.pathname==="/api/status"){const s=(await idx(env,false,ctx)).filter(x=>(x.video||x.file_id)&&!String(x.id).startsWith("linkstogo/"));return Response.json({ok:true,songs:s.length,playable:s.length,artists:new Set(s.flatMap(x=>x.artists&&x.artists.length?x.artists:['YidMusic'])).size,bot:!!env.BOT_TOKEN,vault:!!env.CHANNEL_ID,storage:"yidmusic",kv:false,auto:true,autoChecked:AUTO.checked,autoFound:AUTO.items?AUTO.items.length:0,newest:s.length?[...s].sort(byDate)[0].date:null},{headers:{"cache-control":"no-store"}});}
 if(u.pathname==="/api/refresh"){const s=(await idx(env,true,ctx)).filter(x=>x.video||x.file_id);
   return Response.json({ok:true,checked:AUTO.checked,found:AUTO.items?AUTO.items.length:0,songs:s.length,newest:s.length?[...s].sort(byDate)[0].date:null},{headers:{"cache-control":"no-store"}});}
 if(u.pathname==="/api/ingest"&&req.method==="POST"){
   if(!env.INGEST_SECRET||req.headers.get("x-secret")!==env.INGEST_SECRET)return new Response("no",{status:401});
   if(!env.BOT_TOKEN||!env.CHANNEL_ID)return new Response("vault not configured",{status:503});
   const items=await req.json();
   // Ingest must merge over the FRESHEST pinned index, never the 5-min
   // cache: stale-cache merges overwrote earlier chunks (proven 2026-12-28).
   const pinned=await readPinned(env).catch(()=>null);
   const cur=[...((pinned&&pinned.data)||SEED)];const pos=new Map(cur.map((x,i)=>[x.id,i]));
   const normD=x=>String(x||"").toLowerCase().split("•")[0].replace(/\[.*?\]/g," ").replace(/[^a-z0-9\u0590-\u05ff]+/g," ").trim();
   const dupKey=x=>{const a=normD(x.artist),t=normD(x.title);return(a&&a!=="yidmusic"&&t)?t+"|"+a:null};
   const seenKeys=new Set(cur.map(dupKey).filter(Boolean));
   let added=0;for(const it of items){
   if(it.delete){const pre=String(it.id).replace(/\*$/,"");for(let i=cur.length-1;i>=0;i--)if(cur[i].id===it.id||cur[i].id.startsWith(pre))cur.splice(i,1);continue;}
   if(String(it.id).startsWith("linkstogo/"))continue;
   if(pos.has(it.id)){const old=cur[pos.get(it.id)];
     cur[pos.get(it.id)]={...old,...it,artist:it.artist||old.artist,
       artists:(it.artists&&it.artists.length)?it.artists:old.artists,
       added:old.added||it.added,cover:it.cover||old.cover,cover_file_id:it.cover_file_id||old.cover_file_id,title:(it.title&&!/^\d+ \d+$/.test(it.title))?it.title:(old.title||it.title)};}
   else{const dk=dupKey(it);if(dk&&seenKeys.has(dk))continue;if(dk)seenKeys.add(dk);cur.unshift({...it,added:it.added||Date.now()});added++;}}
   const trimmed=cur.sort(byDate).slice(0,50000).map(x=>{const{src,...r}=x;return{...r,text:(x.text||"").slice(0,200)}});
   await saveIndex(env,trimmed);
   return Response.json({added,total:trimmed.length,storage:"private-vault"});}
 // Fast start prefix cache: first 256KB of a song kept in Cloudflare Cache
 // API (per colo). Warm/next-song preload fills it before the tap; a play
 // then gets its first bytes from the edge instantly while Telegram serves
 // the rest. Range responses shorter than requested are valid 206s; the
 // browser simply asks for the next range.
 const PREFIX=1048576;
 const prefixKey=id=>"https://yidmusic-index.internal/prefix/"+encodeURIComponent(id);
 async function upstream(env,s,range,ctx){
   if(s.video){const f=await fetch(s.video,{headers:range?{range}:{}});
     return{f,type:"video/mp4"};}
   if(s.file_id&&env.BOT_TOKEN){
     for(let attempt=0;attempt<2;attempt++){
       const path=await filePath(env,s.file_id,ctx,attempt>0);
       if(!path)break;
       const f=await fetch(`https://api.telegram.org/file/bot${env.BOT_TOKEN}/${path}`,{headers:range?{range}:{}});
       if((f.status===404||f.status===410)&&attempt===0){FILEPATH.delete(s.file_id);continue;}
       const ext=(path.split(".").pop()||"").toLowerCase();
       return{f,type:MIME[ext]||(s.kind==="video"?"video/mp4":"audio/mpeg")};}
   }
   return null;}
 async function fillPrefix(env,s,ctx){
   try{const hit=await caches.default.match(prefixKey(s.id));if(hit)return true;}catch(e){}
   const up=await upstream(env,s,"bytes=0-"+(PREFIX-1),ctx);
   if(!up||!(up.f.status===200||up.f.status===206))return false;
   const cr=up.f.headers.get("content-range")||"";
   const total=cr.includes("/")?cr.split("/")[1]:(up.f.headers.get("content-length")||"");
   const reader=up.f.body.getReader();const chunks=[];let got=0;
   while(got<PREFIX){const{done,value}=await reader.read();if(done)break;
     chunks.push(value);got+=value.length;}
   try{await reader.cancel();}catch(e){}
   if(!got)return false;
   const buf=new Uint8Array(got);let off=0;
   for(const c of chunks){buf.set(c.subarray(0,Math.min(c.length,got-off)),off);off+=c.length;if(off>=got)break;}
   const resp=new Response(buf,{headers:{"content-type":up.type,"x-total":String(total||got),
     "cache-control":"public,max-age=604800"}});
   try{await caches.default.put(prefixKey(s.id),resp);}catch(e){}
   return true;}
 if(u.pathname.startsWith("/api/warm/")){
   const id=decodeURIComponent(u.pathname.slice(10));
   const s=await findSong(env,id,ctx);
   if(!s)return new Response("not found",{status:404});
   const ok=await fillPrefix(env,s,ctx);
   return new Response(null,{status:ok?204:409});}
 if(u.pathname.startsWith("/api/stream/")){
   const id=decodeURIComponent(u.pathname.slice(12));
   const range=req.headers.get("range");
   const rm=range&&range.match(/bytes=(\d+)-(\d*)/);
   const rStart=rm?+rm[1]:0, rEnd=rm&&rm[2]?+rm[2]:null;
   // Serve from prefix cache when the requested range starts inside it.
   if(rStart<PREFIX){
     try{const hit=await caches.default.match(prefixKey(id));
       if(hit){const buf=await hit.arrayBuffer();const total=hit.headers.get("x-total")||buf.byteLength;
         if(rStart<buf.byteLength){
           const end=Math.min(rEnd===null?buf.byteLength-1:rEnd,buf.byteLength-1);
           const slice=buf.slice(rStart,end+1);
           const h={"content-type":hit.headers.get("content-type")||"audio/mpeg",
             "content-range":`bytes ${rStart}-${end}/${total}`,
             "content-length":String(slice.byteLength),"accept-ranges":"bytes",
             "content-disposition":"inline","cache-control":"public,max-age=86400,immutable"};
           return new Response(slice,{status:206,headers:h});}}}catch(e){}
   }
   try{const hit=await caches.default.match(req);if(hit)return hit;}catch(e){}
   const s=await findSong(env,id,ctx);
   if(!s)return new Response("not found",{status:404});
   const up=await upstream(env,s,range,ctx);
   if(!up)return new Response("not copied yet",{status:409});
   const f=up.f;
   const h=new Headers(f.headers);
   h.set("cache-control","public,max-age=86400,immutable");
   h.set("accept-ranges","bytes");
   h.set("content-disposition","inline");
   h.delete("set-cookie");
   const ct=h.get("content-type");
   if(!ct||ct.includes("octet-stream"))h.set("content-type",up.type);
   const resp=new Response(f.body,{status:f.status,headers:h});
   if(ctx&&(f.status===200||f.status===206)&&rStart===0)
     ctx.waitUntil(fillPrefix(env,s,ctx).catch(()=>{}));
   return resp;}
 if(u.pathname==="/manifest.json")return Response.json({name:"YidMusic",short_name:"YidMusic",start_url:"/",scope:"/",display:"standalone",background_color:"#000000",theme_color:"#000000",icons:[{src:"/icon.svg",sizes:"any",type:"image/svg+xml",purpose:"any"}]});
 return new Response(HTML,{headers:{"content-type":"text/html;charset=utf-8","cache-control":"no-cache"}});
}};
'''
final=(worker.replace('__SEED__',json.dumps(seed,ensure_ascii=False))
             .replace('__HTML__',json.dumps(html,ensure_ascii=False)))
open('/home/hatch/workspace/yidmusic/worker.js','w').write(final)
print("worker",len(final),"seed items",len(seed))
