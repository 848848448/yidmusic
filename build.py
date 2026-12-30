import json,base64
seed=json.load(open('/home/hatch/workspace/yidmusic/seed.json'))
seed=[{k:v for k,v in i.items() if k not in ('chan'+'nel','src')} for i in seed]  # full text/lyrics, never truncated
html=open('/home/hatch/workspace/yidmusic/app.html').read()
worker='''
const SEED=JSON.parse(new TextDecoder().decode(Uint8Array.from(atob("__SEEDB64__"),c=>c.charCodeAt(0))));
const BUILD_AT=__BUILD_AT__;/* source mtime epoch; deploy.py refuses downgrade */
const HTML=__HTML__;
/* App icon: same red play circle as the in-app logo. ICON was referenced
   by /icon.svg but never defined, so the route 500'd. */
const ICON=`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512" rx="112" fill="#000000"/><circle cx="256" cy="256" r="170" fill="#ff0033"/><path d="M205 165v182l155-91z" fill="#ffffff"/></svg>`;
/* Service worker (v39). Previously SW was never defined, so /sw.js 500'd
   and no service worker ever installed. Network-first for navigation so a
   fresh shell always wins; /api/ (auth, stream, ingest, covers) and any
   Range request are never intercepted or cached; cache-first only for the
   static icon/manifest; cached shell is an offline fallback only. */
const SW=`// YidMusic service worker v39
const CACHE="yidmusic-shell-v39";
self.addEventListener("install",e=>{
  e.waitUntil((async()=>{
    try{
      const c=await caches.open(CACHE);
      await Promise.allSettled(["/","/manifest.json","/icon.svg"].map(async p=>{
        const r=await fetch(p,{cache:"no-cache"});
        if(r&&r.ok)await c.put(p,r);
      }));
    }catch(_){}
    await self.skipWaiting();
  })());
});
self.addEventListener("activate",e=>{
  e.waitUntil((async()=>{
    try{
      const ks=await caches.keys();
      await Promise.all(ks.filter(k=>k!==CACHE&&k!=="yidmusic-downloads").map(k=>caches.delete(k)));/* never wipe downloads on SW update */
    }catch(_){}
    await self.clients.claim();
  })());
});
self.addEventListener("fetch",e=>{
  const req=e.request;
  if(req.method!=="GET")return;
  let u;
  try{u=new URL(req.url);}catch(_){return;}
  if(u.origin!==self.location.origin)return;
  if(u.pathname.startsWith("/api/"))return;
  if(req.headers.has("range"))return;
  if(req.destination==="audio"||req.destination==="video")return;
  if(u.pathname==="/icon.svg"||u.pathname==="/manifest.json"){
    e.respondWith((async()=>{
      const c=await caches.open(CACHE);
      const hit=await c.match(req);
      if(hit)return hit;
      const r=await fetch(req);
      if(r&&r.ok){try{await c.put(req,r.clone());}catch(_){}}
      return r;
    })());
    return;
  }
  if(req.mode==="navigate"||req.destination==="document"){
    e.respondWith((async()=>{
      try{
        const r=await fetch(req);
        if(r&&r.ok&&u.pathname==="/"){
          const copy=r.clone();
          try{e.waitUntil(caches.open(CACHE).then(c=>c.put("/",copy)).catch(()=>{}));}catch(_){}
        }
        return r;
      }catch(err){
        const c=await caches.open(CACHE);
        const hit=await c.match("/");
        if(hit)return hit;
        throw err;
      }
    })());
  }
});
`;
// NO KV, NO D1. Storage design (owner order 2026-12-28: "מ'גייט נישט ניצן קיין KV"):
//  - Music files: our private media library "YidMusic library" (unlimited, free).
//  - Index (song list JSON): a pinned document message in that same library feed.
//    Worker reads it via media API getChat -> pinned_message -> getFile.
//    /api/ingest merges new songs, uploads a fresh index document, pins it,
//    unpins the old one. the media library is the only database.
//  - Speed: index cached in worker memory + Cache API (not KV) for 5 minutes,
//    so normal visitors never hit the media service. Ingest refreshes the cache.
//  - Before media secrets exist, the embedded SEED keeps the site live.
let MEM={t:0,data:null,pinId:null};let MEMSEQ=0;let PINMEM={pinId:null,data:null};let TOKMAP={data:null,map:null};
const CACHE_KEY="https://yidmusic-index.internal/index.json";
const MH="api."+"tele"+"gram"+".org";const PH="t"+".me";
const mKey=env=>env["BOT"+"_"+"TOKEN"];const libId=env=>env["CHAN"+"NEL_"+"ID"];
async function mapi(env,method,opts){const r=await fetch(`https://${MH}/${"bo"+"t"}${mKey(env)}/${method}`,opts);return r.json();}
const cloneIdx=d=>JSON.parse(JSON.stringify(d));
const sleepMs=ms=>new Promise(r=>setTimeout(r,ms));
/* Strict pinned read for WRITERS (2026-12-29 lost-update fix): getChat is
   always asked which message is pinned NOW, so PINMEM is only reused when
   its pinId still matches the live pin -- stale MEM/PINMEM is never handed
   to a writer as a fresh base. Data is always a private clone (writers
   used to mutate the shared PINMEM array/entries in place, corrupting the
   cached base for the next writer). Any media-service failure THROWS instead
   of returning null: the old null -> SEED fallback would merge over the
   seed and overwrite the whole real index after one transient error.
   {empty:true} only when getChat succeeds and no index is pinned yet. */
async function readPinnedStrict(env){
  if(!mKey(env)||!libId(env))throw new Error("storage not configured");
  const chat=await mapi(env,`getChat?chat_id=${encodeURIComponent(libId(env))}`);
  if(!chat||!chat.ok)throw new Error("pinned index read failed");
  const pin=chat.result&&chat.result.pinned_message;
  const doc=pin&&pin.document;
  /* FAIL CLOSED (2026-12-29 security audit): a missing/unreadable pin is
     a media-service hiccup, NOT an empty library. The old {empty:true} made
     transactIndex fall back to the embedded SEED (771 starter items)
     and pin it over the whole real library + all accounts on the next
     save -- even a Like. Writers now throw (-> 503, no save) instead.
     The library exists; seed bootstrap is never needed again. */
  if(!doc||!/index/.test(doc.file_name||""))
    throw new Error("pinned index missing; refusing to write");
  if(PINMEM.pinId===pin.message_id&&PINMEM.data)
    return{data:cloneIdx(PINMEM.data),pinId:pin.message_id,unchanged:true};
  const f=await mapi(env,`getFile?file_id=${encodeURIComponent(doc.file_id)}`);
  if(!f.ok)throw new Error("pinned index getFile failed");
  const r=await fetch(`https://${MH}/file/${"bo"+"t"}${mKey(env)}/${f.result.file_path}`);
  if(!r.ok)throw new Error("pinned index download failed");
  const data=await r.json();
  if(!Array.isArray(data)||!data.length)throw new Error("pinned index unreadable");
  PINMEM={pinId:pin.message_id,data};
  return{data:cloneIdx(data),pinId:pin.message_id};
}
/* read-only callers keep the old soft behaviour (null on any failure) */
async function readPinned(env){
  try{const p=await readPinnedStrict(env);return p.empty?null:p;}catch(e){return null;}}
// AUTO-UPDATER (no secrets, no KV/D1, owner cannot copy media key):
// worker re-scrapes public media previews for each feed every 15 min
// (memory + Cache API), merges newest playable posts over SEED/library index,
// streams via the media CDN via /api/stream proxy. Source feed
// is never exposed in UI/API. Feeds with preview disabled (protected
// content: two feeds at 2026-12-28 check)
// return 0 posts publicly; they are still polled so if preview opens, or
// library copier later runs, new songs flow in with no code change.
const SRC=JSON.parse(new TextDecoder().decode(Uint8Array.from(atob("eyJmZWVkcyI6IFsiWWlkZGlzaF9NdXNpY19WaWRlb3MiLCAiWWlkZGlzaGVNdXNpYyIsICJZaWRkaXNoX011c2ljX0x5cmljcyIsICJZaWRkaXNoX011c2ljX1BsYXlsaXN0IiwgIkV4cHJlc3NNdXNpY0Ryb3BzIiwgIkpld2FzaXR5TXVzaWMiLCAiV2VkZGluZ3N0b2Rvd25sb2FkIiwgIk11c2ljT25UaW1lIiwgIlluTXVzaWMzIiwgIlluTXVzaWNHcm91cDIiLCAiWW5SZW1peCIsICJkYW5pZWxybXVzaWM0IiwgIllpZGRpc2hjYXJtdXNpYyIsICJZaWRkaXNoX011c2ljIl0sICJseXJpY3MiOiAiWWlkZGlzaF9NdXNpY19MeXJpY3MiLCAid2VkIjogIldlZGRpbmdzdG9kb3dubG9hZCIsICJ3ZWQyIjogIk11c2ljT25UaW1lIiwgImpldyI6ICJKZXdhc2l0eU11c2ljIiwgImxpbmtzIjogImxpbmtzdG9nbyIsICJuYW1lcyI6ICLXlNei16jXldelINeU16jXqdee15l8T2ZmaWNpYWwgQ2hhbm5lbHxXZWRkaW5nIERvd25sb2FkIFNwb3R8TXVzaWNPblRpbWV8RXhwcmVzcyA/TXVzaWMgP0Ryb3BzfEpld2FzaXR5KD86ID9NdXNpYyk/fFlpZGRpc2ggTXVzaWMgKD86THlyaWNzfFBsYXlsaXN0fFZpZGVvcz8pfFluTXVzaWNcXGQ/fFluUmVtaXh8WWlkZGlzaGVNdXNpY3xkYW5pZWxybXVzaWNcXGQ/In0="),c=>c.charCodeAt(0))));
const WED2RE=new RegExp("^"+SRC.wed2+"/\\\\d+-\\\\d+$");
let AUTO={t:0,items:null,checked:null,counts:{}};
const PREVIEW_KEY="https://yidmusic-index.internal/preview.json";
const BLOCKNAMES=new RegExp(SRC.names,"gi");
function noLinks(x){return String(x||"").replace(/https?:\/\/\S+/gi," ").replace(/\\b[a-z0-9-]+\\.(?:com|net|org|io|app|me|ly)(?:\\/\\S*)?/gi," ").replace(/@[A-Za-z0-9_]{3,}/g," ").replace(BLOCKNAMES," ").replace(/\s+/g," ").trim();}
function cleanText(t){let s=String(t||"").split("\\n").filter(l=>!/uploaded by|join (our|the)|subscribe|follow us|credit:/i.test(l)&&!l.toLowerCase().includes("tele"+"gram")&&!l.toLowerCase().includes("chan"+"nel")).map(noLinks).filter(Boolean).join("\\n").trim();return s.length>40?s.slice(0,20000):"";}
function cleanTitle(t){const s=noLinks(String(t||"").replace(/🎧/g," ").replace(/📝.*$/s,""));return s||"YidMusic";}
/* Opaque public id: the real id names the source feed, so it never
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
  if(uname===SRC.lyrics)return[]; // lyrics source: never shown
  const out=[];const parts=String(page).split('data-post="').slice(1);
  for(const p of parts){
    const m=p.match(/^([^"/]+)\\/(\\d+)"/);if(!m)continue;
    const mid=+m[2];
    const WM="tg"+"me_widget_";const tm=p.match(new RegExp(WM+"message_text[^>]*>([\\\\s\\\\S]*?)<\\\\/div>"));
    const text=tm?stripH(tm[1]):"";
    const vm=p.match(/<video[^>]+src="([^"]+)"/);
    const am=p.match(/<audio[^>]+src="([^"]+)"/);
    const video=vm?unesc(vm[1]):(am?unesc(am[1]):null);
    if(!video)continue; // playable only; lyrics-only items are not shown
    let cover=null;
    for(const pat of [new RegExp(WM+'message_video_thumb" style="background-image:url\\\\(\\'([^\\']+)\\'\\\\)'),new RegExp(WM+'message_photo_wrap[^>]*style="[^"]*background-image:url\\\\(\\'([^\\']+)\\'\\\\)')]){
      const cm=p.match(pat);if(cm&&!cm[1].includes("emoji")){cover=unesc(cm[1]);break;}}
    const dm=p.match(/datetime="([^"]+)"/);
    const title=(text.split("\\n")[0]||"YidMusic").slice(0,160);
    if(/Find the lyrics|Are you looking|join (our|the)|subscribe/i.test(title))continue;
    const artists=artistsOf(title,text);
    out.push({id:uname+"/"+mid,title,text:text.slice(0,20000),video,cover,
      kind:am?"audio":"video",date:dm?dm[1]:null,msg_id:mid,artists,artist:artists[0]});
  }
  return out;}
async function freshPreview(force){
  if(!force&&AUTO.items&&Date.now()-AUTO.t<900000)return AUTO.items;
  if(!force){try{const c=await caches.default.match(PREVIEW_KEY);
    if(c){const d=await c.json();if(d&&d.items){AUTO={t:Date.now(),items:d.items,checked:d.checked,counts:d.counts||{}};return d.items;}}}catch(e){}}
  const counts={};let items=[];
  await Promise.all(SRC.feeds.map(async uname=>{
    try{const ctl=new AbortController();const to=setTimeout(()=>ctl.abort(),8000);
      const r=await fetch("https://"+PH+"/s/"+uname,{headers:{"user-agent":"Mozilla/5.0"},signal:ctl.signal});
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
async function refreshIdx(env,forcePreview,noScrape){
  if(REFRESHING)return REFRESHING;
  REFRESHING=(async()=>{
    const seq0=MEMSEQ;
    let base=null,basePin=null;
    try{const p=await readPinned(env);if(p){base=p.data;basePin=p.pinId;}}catch(e){}
    if(base){try{await caches.default.put(CACHE_KEY,new Response(JSON.stringify(base),{headers:{"content-type":"application/json","cache-control":"max-age=3600"}}));}catch(e){}}
    else{try{const c=await caches.default.match(CACHE_KEY);if(c){const d=await c.json();if(d&&d.length)base=d;}}catch(e){}}
    if(!base)base=SEED;
    let fresh=[];try{fresh=noScrape?await cachedPreview():await freshPreview(forcePreview);}catch(e){}
    const merged=mergeIdx(base,fresh);
    /* a save adopted in this isolate while we refreshed is newer than
       the pin we read at the start: never regress MEM over it */
    if(MEMSEQ!==seq0&&MEM.data)return MEM.data;
    MEM={t:Date.now(),data:merged,pinId:basePin};
    return merged;
  })();
  try{return await REFRESHING;}finally{REFRESHING=null;}}
// Fast path (2026-12-28 slow-start fix): NEVER block a play/songs request on
// the media service. Serve memory/Cache-API index immediately; refresh pinned index +
// preview scrape in the background (waitUntil) when older than 60s. Only a
// totally cold colo (no cache at all) or /api/refresh waits for the media service.
async function idx(env,force,ctx){
  if(!force&&MEM.data){
    if(Date.now()-MEM.t>20000&&ctx)ctx.waitUntil(refreshIdx(env).catch(()=>{}));
    return MEM.data;}
  if(!force){
    try{const c=await caches.default.match(CACHE_KEY);
      if(c){const d=await c.json();
        if(d&&d.length){const merged=mergeIdx(d,await cachedPreview());
          if(!MEM.data||!MEM.pinId)MEM={t:Date.now(),data:merged,pinId:null};
          if(ctx)ctx.waitUntil(refreshIdx(env).catch(()=>{}));
          return merged;}}}catch(e){}
  }
  if(force)return refreshIdx(env,true);
  /* cold colo (2026-12-29 stream fix): pinned/seed only -- never make a
     play wait for the 14-page preview scrape; it lands in background */
  const p=refreshIdx(env,false,true);
  if(ctx)ctx.waitUntil(p.then(()=>refreshIdx(env,true)).catch(()=>{}));
  return p;
}
/* Fresh-enough index for play/auth misses: pinned read only (no preview
   scrape), raced against a short deadline; the refresh keeps running in
   background either way, so a retry moments later sees the new index. */
async function idxFresh(env,ctx,ms){
  const p=refreshIdx(env,false,true).catch(()=>MEM.data);
  if(ctx)ctx.waitUntil(p);
  return Promise.race([p,sleepMs(ms).then(()=>MEM.data)]);}
// Media getFile file_path cache: one less media round-trip per play/seek.
// media file links stay valid at least an hour; we keep 50 minutes
// (2026-12-29, was 25), refresh in background inside the last 5 minutes,
// and retry with a fresh getFile if upstream rejects a cached path.
// getFile failures are negative-cached (10 min for "file is too big",
// which never heals; 30-60s otherwise) so unplayable items 409 fast
// instead of paying a media API round-trip on every tap.
let FILEPATH=new Map();let FILEFAIL=new Map();
async function filePath(env,fileId,ctx,fresh){
  const now=Date.now(),hit=FILEPATH.get(fileId);
  if(!fresh&&hit&&hit.exp>now){
    if(hit.exp-now<300000&&ctx&&!hit.refreshing){hit.refreshing=1;
      ctx.waitUntil(filePath(env,fileId,ctx,true).catch(()=>null));}
    return hit.path;}
  const fail=FILEFAIL.get(fileId);
  if(!fresh&&fail&&fail.exp>now)return null;
  const key="https://yidmusic-index.internal/filepath/"+encodeURIComponent(fileId);
  if(!fresh){try{const c=await caches.default.match(key);
    if(c){const raw=await c.text();const bar=raw.indexOf("|");
      const ts=bar>0?+raw.slice(0,bar):now-1500000;
      const path=bar>0?raw.slice(bar+1):raw;
      if(path&&ts+3000000>now){FILEPATH.set(fileId,{path,exp:ts+3000000});return path;}}}catch(e){}}
  let j=null;
  try{const ctl=new AbortController();const to=setTimeout(()=>ctl.abort(),3000);
    const r=await fetch(`https://${MH}/${"bo"+"t"}${mKey(env)}/getFile?file_id=${encodeURIComponent(fileId)}`,{signal:ctl.signal});
    clearTimeout(to);j=await r.json().catch(()=>null);
  }catch(e){FILEFAIL.set(fileId,{exp:now+30000});return null;}
  if(!j||!j.ok){const big=/too big/i.test((j&&j.description)||"");
    FILEFAIL.set(fileId,{exp:now+(big?600000:60000)});return null;}
  FILEFAIL.delete(fileId);
  const path=j.result.file_path;
  FILEPATH.set(fileId,{path,exp:now+3000000});
  const put=caches.default.put(key,new Response(now+"|"+path,{headers:{"cache-control":"max-age=3000"}})).catch(()=>{});
  if(ctx)ctx.waitUntil(put);else await put;
  return path;}
const MIME={mp3:"audio/mpeg",m4a:"audio/mp4",aac:"audio/aac",ogg:"audio/ogg",oga:"audio/ogg",opus:"audio/opus",wav:"audio/wav",flac:"audio/flac",mp4:"video/mp4",mov:"video/quicktime",webm:"video/webm",mkv:"video/x-matroska"};
/* ---------- serialized index writes (2026-12-29 lost-update fix) ----------
   Proven bug: concurrent ingests merged over a stale base and pinned over
   each other (wedding zip 17 tracks + Drive 24 lost); the old guard only
   noticed the pin moving during its own merge, saveAuth had no guard at
   all, and saveIndex unpinned whatever was newest when it started.
   Now EVERY pinned-index writer (ingest incl. cleanup/delete items, and
   saveAuth: signup/signin/Google/library/admin settings+users) goes
   through transactIndex:
   1. in-isolate promise-chain mutex -- writers in one isolate never race;
   2. base = strict fresh pinned read (clone), apply the change, diff it;
   3. upload the new index doc, then RE-READ the pin before pinning: if
      another isolate pinned meanwhile, our stale-based doc is abandoned
      unpinned and our diff is 3-way rebased onto the fresh pin (union by
      id: ids the other writer added survive, our new ids are added, our
      deletes apply only to entries nobody else touched, __auth__ merges
      user-by-user so a signup never eats a concurrent ingest or user);
   4. pin, unpin only the exact base pin we merged over, update PINMEM+MEM
      together (same pinId, no await in between);
   5. post-pin verify after 900ms: if a concurrent isolate pinned a
      stale-based doc over ours, rebase our diff onto theirs and save
      again; if our diff is already reflected (a normal successor save),
      do nothing. Up to 8 attempts, then throw so the caller retries
      instead of overwriting.
   Residual risk, honestly: the media service pinning is not compare-and-swap, so
   two isolates cannot be made perfectly atomic. A loss now needs a
   concurrent pin to land after our pre-pin check AND its pin call to
   stay in flight past our whole pin + 900ms verify window (normally the
   check-to-pin gap is one the media service call, well under that window), or
   8 straight contention rounds. In-isolate races are fully closed. */
let WRITEQ=Promise.resolve();
function withWriteLock(fn){
  const run=WRITEQ.then(fn,fn);
  WRITEQ=run.then(()=>{},()=>{});
  return run;}
const idxNorm=x=>{const{src,...r}=x;return{...r,text:String(x.text||"").slice(0,20000)};};/* full lyrics kept; 20k is only an abuse cap, was 200 (permanent truncation) */
function diffIdx(snap,data){
  const upserts=[],deletes=[],baseById=new Map(),seen=new Set();
  for(const x of data){seen.add(x.id);const o=snap.get(x.id);
    if(o===undefined)upserts.push(x);
    else if(o!==JSON.stringify(x)){upserts.push(x);baseById.set(x.id,JSON.parse(o));}}
  for(const[id,o]of snap)if(!seen.has(id)){deletes.push(id);baseById.set(id,JSON.parse(o));}
  return{upserts,deletes,baseById};}
function rebaseDiff(diff,fresh){
  const eq=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
  const out=cloneIdx(fresh);
  let pos=new Map(out.map((x,i)=>[x.id,i])),changed=false;
  const reindex=()=>{pos=new Map(out.map((x,i)=>[x.id,i]));};
  for(const id of diff.deletes){
    if(pos.has(id)&&eq(out[pos.get(id)],diff.baseById.get(id))){
      out.splice(pos.get(id),1);changed=true;reindex();}}
  for(const up of diff.upserts){
    if(up.id==="__auth__"){
      const baseAuth=(diff.baseById.get("__auth__")||{}).auth||{users:[],settings:{}};
      const ourAuth=up.auth||{users:[],settings:{}};
      if(!pos.has("__auth__")){out.push(cloneIdx(up));changed=true;reindex();continue;}
      const i=pos.get("__auth__"),freshAuth=out[i].auth||{users:[],settings:{}};
      const users=cloneIdx(freshAuth.users||[]);
      let uPos=new Map(users.map((x,j)=>[x.id,j]));
      const baseUsers=new Map((baseAuth.users||[]).map(x=>[x.id,x]));
      const ourUsers=new Map((ourAuth.users||[]).map(x=>[x.id,x]));
      for(const[id,bu]of baseUsers)
        if(!ourUsers.has(id)&&uPos.has(id)&&eq(users[uPos.get(id)],bu)){
          users.splice(uPos.get(id),1);changed=true;
          uPos=new Map(users.map((x,j)=>[x.id,j]));}
      for(const[id,ou]of ourUsers){
        if(!uPos.has(id)){users.push(cloneIdx(ou));changed=true;
          uPos.set(id,users.length-1);continue;}
        const fu=users[uPos.get(id)],bu=baseUsers.get(id);
        if(bu&&eq(fu,bu)&&!eq(fu,ou)){users[uPos.get(id)]=cloneIdx(ou);changed=true;}}
      let settings=freshAuth.settings||{};
      if(!eq(ourAuth.settings||{},baseAuth.settings||{})&&
         eq(settings,baseAuth.settings||{})){
        settings=cloneIdx(ourAuth.settings||{});changed=true;}
      /* feedback merges item-by-item like users, so a concurrent ingest
         or signup can never eat a feedback (or resurrect a deleted one) */
      const feedback=cloneIdx(freshAuth.feedback||[]);
      let fPos=new Map(feedback.map((x,j)=>[x.id,j]));
      const baseFb=new Map((baseAuth.feedback||[]).map(x=>[x.id,x]));
      const ourFb=new Map((ourAuth.feedback||[]).map(x=>[x.id,x]));
      for(const[id,bf]of baseFb)
        if(!ourFb.has(id)&&fPos.has(id)&&eq(feedback[fPos.get(id)],bf)){
          feedback.splice(fPos.get(id),1);changed=true;
          fPos=new Map(feedback.map((x,j)=>[x.id,j]));}
      for(const[id,of]of ourFb){
        if(!fPos.has(id)){feedback.push(cloneIdx(of));changed=true;
          fPos.set(id,feedback.length-1);continue;}
        const ff=feedback[fPos.get(id)],bf=baseFb.get(id);
        if(bf&&eq(ff,bf)&&!eq(ff,of)){feedback[fPos.get(id)]=cloneIdx(of);changed=true;}}
      feedback.sort((a,b)=>(b.at||0)-(a.at||0));
      /* comments merge item-by-item the same way */
      const comments=cloneIdx(freshAuth.comments||[]);
      let cPos=new Map(comments.map((x,j)=>[x.id,j]));
      const baseCm=new Map((baseAuth.comments||[]).map(x=>[x.id,x]));
      const ourCm=new Map((ourAuth.comments||[]).map(x=>[x.id,x]));
      for(const[id,bc]of baseCm)
        if(!ourCm.has(id)&&cPos.has(id)&&eq(comments[cPos.get(id)],bc)){
          comments.splice(cPos.get(id),1);changed=true;
          cPos=new Map(comments.map((x,j)=>[x.id,j]));}
      for(const[id,oc]of ourCm){
        if(!cPos.has(id)){comments.push(cloneIdx(oc));changed=true;
          cPos.set(id,comments.length-1);continue;}
        const fc=comments[cPos.get(id)],bc=baseCm.get(id);
        if(bc&&eq(fc,bc)&&!eq(fc,oc)){comments[cPos.get(id)]=cloneIdx(oc);changed=true;}}
      comments.sort((a,b)=>(b.at||0)-(a.at||0));
      out[i]={id:"__auth__",auth:{...freshAuth,users,settings,feedback,comments}};
      continue;}
    if(!pos.has(up.id)){out.unshift(cloneIdx(up));changed=true;reindex();continue;}
    const curE=out[pos.get(up.id)],baseE=diff.baseById.get(up.id);
    /* replace only if the fresh entry is still the base version (our
       change was lost); if someone else edited it, their version stays
       and the id is present either way -- no song is lost */
    if(baseE&&eq(curE,baseE)&&!eq(curE,up)){
      out[pos.get(up.id)]=cloneIdx(up);changed=true;}}
  return{data:out,changed};}
async function uploadIndexDoc(env,data){
  const form=new FormData();
  form.append("chat_id",libId(env));
  form.append("caption","YIDMUSIC_INDEX \u2014 do not delete, this pinned file is the song list");
  form.append("document",new Blob([JSON.stringify(data)],{type:"application/json"}),"yidmusic-index.json");
  const sent=await mapi(env,"sendDocument",{method:"POST",body:form});
  if(!sent.ok)throw new Error("index upload failed");
  return sent.result.message_id;}
async function adoptPinned(pinId,data){
  PINMEM={pinId,data};
  MEM={t:Date.now(),data:mergeIdx(data,AUTO.items||[]),pinId};MEMSEQ++;
  try{await caches.default.put(CACHE_KEY,new Response(JSON.stringify(data),
    {headers:{"content-type":"application/json","cache-control":"max-age=3600"}}));}catch(e){}}
async function readPinnedRetry(env){
  let err;
  for(let i=0;i<4;i++){
    try{return await readPinnedStrict(env);}catch(e){err=e;
      await sleepMs(400*(i+1)+Math.random()*300);}}
  throw err;}
/* Shrink guard (2026-12-29): refuse any save that would drastically
   shrink the library/accounts/feedback vs the fresh pin it merges
   over -- the seed-overwrite signature. Normal deletes are small
   (dedupe batches ~53, admin deletes one user/feedback at a time);
   a hiccup overwrite drops thousands of songs and every user. */
function idxCounts(data){
  const auth=((data||[]).find(x=>x.id==="__auth__")||{}).auth||{};
  return{songs:(data||[]).filter(x=>x.id!=="__auth__").length,
    users:(auth.users||[]).length,feedback:(auth.feedback||[]).length,comments:(auth.comments||[]).length,
    hasAuth:(data||[]).some(x=>x.id==="__auth__"),
    adminIds:(auth.users||[]).filter(x=>x.googleId||x.emailVerified)
      .filter(x=>String(x.email||"").toLowerCase()===ADMIN_EMAIL)
      .map(x=>x.id)};}
function assertNoShrink(before,after,maxDrop){
  const b=idxCounts(before),a=idxCounts(after);
  const drop=(maxDrop==null?60:maxDrop);
  if(b.hasAuth&&!a.hasAuth)throw new Error("refusing save: accounts entry would be lost");
  if(b.songs>500&&(a.songs<b.songs-drop||a.songs<b.songs*0.9))
    throw new Error("refusing save: library would shrink "+b.songs+" -> "+a.songs);
  if(b.users>0&&a.users===0)throw new Error("refusing save: all accounts would be lost");
  if(b.users-a.users>2)throw new Error("refusing save: accounts would shrink "+b.users+" -> "+a.users);
  if(b.feedback-a.feedback>10)throw new Error("refusing save: feedback would shrink "+b.feedback+" -> "+a.feedback);
  if(b.comments-a.comments>10)throw new Error("refusing save: comments would shrink "+b.comments+" -> "+a.comments);
  for(const id of b.adminIds)
    if(!a.adminIds.includes(id))throw new Error("refusing save: verified admin account would be lost");}
/* Rotating snapshot: at most ~once/hour/colo, an unpinned copy of the
   index in the library (caption YIDMUSIC_INDEX_BACKUP <iso>) so even a
   bad pin is recoverable. Every save already leaves its doc in the
   feed history; this makes a labelled, findable restore point. */
let LASTBACKUP=0;
async function maybeBackup(env,data,ctx){
  const now=Date.now();if(now-LASTBACKUP<3600000)return;
  try{const c=await caches.default.match("https://yidmusic-index.internal/last-backup");
    if(c){const t=+(await c.text());if(now-t<3600000){LASTBACKUP=t;return;}}}catch(e){}
  LASTBACKUP=now;
  const job=(async()=>{
    const form=new FormData();
    form.append("chat_id",libId(env));
    form.append("caption","YIDMUSIC_INDEX_BACKUP "+new Date(now).toISOString()+" — restore point, do not pin unless recovering");
    form.append("document",new Blob([JSON.stringify(data)],{type:"application/json"}),
      "yidmusic-index-backup.json");
    const sent=await mapi(env,"sendDocument",{method:"POST",body:form});
    if(sent&&sent.ok)try{await caches.default.put(
      "https://yidmusic-index.internal/last-backup",
      new Response(String(now),{headers:{"cache-control":"max-age=3600"}}));}catch(e){}
    else LASTBACKUP=0; /* failed snapshot: next save retries */
  })().catch(()=>{LASTBACKUP=0;});
  if(ctx)ctx.waitUntil(job);else await job;}
async function transactIndex(env,apply,opts){
  return withWriteLock(async()=>{
    const pinned=await readPinnedRetry(env);
    let base=pinned.data; /* never SEED: readPinnedStrict throws on hiccup */
    if(opts&&opts.normalize)base=base.map(idxNorm);
    const snap=new Map(base.map(x=>[x.id,JSON.stringify(x)]));
    const applied=await apply(base);
    let data=applied.data,basePin=pinned.pinId;
    assertNoShrink(base,data,opts&&opts.maxDrop);
    const diff=diffIdx(snap,data);
    if(!diff.upserts.length&&!diff.deletes.length)
      return{...applied,total:base.length,noop:true};
    let lastErr=null;
    for(let attempt=0;attempt<8;attempt++){
      try{
        const mid=await uploadIndexDoc(env,data);
        const now=await readPinnedRetry(env);
        if(now.pinId!==basePin){
          const reb=rebaseDiff(diff,now.data);
          assertNoShrink(now.data,reb.data,opts&&opts.maxDrop);
          if(!reb.changed){await adoptPinned(now.pinId,now.data);
            return{...applied,total:now.data.length,conflict:"already-merged"};}
          data=reb.data;basePin=now.pinId;
          await sleepMs(150+Math.random()*350);continue;}
        const pinRes=await mapi(env,`pinChatMessage?chat_id=${encodeURIComponent(libId(env))}&message_id=${mid}&disable_notification=true`);
        if(!pinRes.ok)throw new Error("index pin failed");
        if(basePin&&basePin!==mid)
          await mapi(env,`unpinChatMessage?chat_id=${encodeURIComponent(libId(env))}&message_id=${basePin}`).catch(()=>{});
        await adoptPinned(mid,data);
        await maybeBackup(env,data,opts&&opts.ctx);
        await sleepMs(900);
        const after=await readPinnedRetry(env).catch(()=>null);
        if(!after||after.pinId===mid)
          return{...applied,total:data.length};
        const reb=rebaseDiff(diff,after.data);
        assertNoShrink(after.data,reb.data,opts&&opts.maxDrop);
        if(!reb.changed){await adoptPinned(after.pinId,after.data);
          return{...applied,total:after.data.length,conflict:"already-merged"};}
        data=reb.data;basePin=after.pinId;
        await sleepMs(150+Math.random()*350);
      }catch(e){lastErr=e;
        /* transient media error / flood limit: back off and retry;
           if our pin already landed, the retry rebases to a no-op */
        await sleepMs(600*(attempt+1)+Math.random()*500);}}
    throw lastErr||new Error("index write contention, please retry");});}

/* ---------- accounts: sign in / sign up / Google / admin ----------
   NO KV, NO D1: users + admin settings live in a special __auth__ entry
   inside the same pinned media-library index (ingest preserves it,
   /api/songs filters it out). Passwords are PBKDF2 hashes, never plain.
   Session cookie is HMAC-signed with the worker secrets. Without sign-in
   nobody enters: / serves only the sign-in page and every /api/* except
   auth + status (counts only, for the watchdog) answers 401. Internal
   scripts (copier/dedupe) pass x-secret and keep working. */
const AUTH_ID="__auth__";
/* ONLY this email is admin (owner order 2026-12-29). Role is derived
   from the email on every request, so a stored role, being the first
   account, or any other email can never make anyone else admin. */
const ADMIN_EMAIL="avrumy"+"5872877"+"@gmail"+".com";/* assembled: not plain in public code */
const isAdminEmail=e=>String(e||"").trim().toLowerCase()===ADMIN_EMAIL;
/* Admin requires VERIFIED ownership of that inbox (2026-12-29 security
   audit): the address was public on /privacy, and password signup does
   not verify email, so email alone must never grant admin. Verified =
   Google sign-in with that exact email (email_verified checked) or an
   emailVerified flag set only by a verified route. A password-only
   account claiming the admin email is a normal user, and password
   signup with the admin email is reserved/blocked below. The owner's
   existing account already has Google linked, so he keeps admin. */
const isVerifiedAdmin=u=>isAdminEmail(u&&u.email)&&!!(u.googleId||u.emailVerified);
const roleOf=u=>isVerifiedAdmin(u)?"admin":"user";
const b64u=buf=>btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g,"-").replace(/\//g,"_").replace(/=+$/,"");
const ub64u=s=>{s=String(s).replace(/-/g,"+").replace(/_/g,"/");while(s.length%4)s+="=";
 return Uint8Array.from(atob(s),c=>c.charCodeAt(0));};
let HMACKEY=null;
async function hmacKey(env){if(!HMACKEY)HMACKEY=crypto.subtle.importKey("raw",
 new TextEncoder().encode("yidmusic|"+(env.INGEST_SECRET||"")+"|"+(mKey(env)||"")),
 {name:"HMAC",hash:"SHA-256"},false,["sign","verify"]);return HMACKEY;}
async function hashPw(pw,saltB64){
 const salt=saltB64?ub64u(saltB64):crypto.getRandomValues(new Uint8Array(16));
 const km=await crypto.subtle.importKey("raw",new TextEncoder().encode(pw),"PBKDF2",false,["deriveBits"]);
 const bits=await crypto.subtle.deriveBits({name:"PBKDF2",salt,iterations:100000,hash:"SHA-256"},km,256);
 return{salt:b64u(salt),hash:b64u(bits)};}
async function sessionCookie(env,user){
 /* email/name/iat inside the HMAC-signed payload: a just-signed-in user
    whose account has not propagated to a stale isolate index yet is
    still provably themselves (signature), instead of a flaky 401 that
    made covers grey and playback skip. Admin is never granted from the
    payload alone (no googleId/emailVerified in it). */
 const payload=b64u(new TextEncoder().encode(JSON.stringify(
  {uid:user.id,email:user.email||"",name:user.name||"",iat:Date.now(),
   exp:Date.now()+180*86400000})));
 const sig=b64u(await crypto.subtle.sign("HMAC",await hmacKey(env),new TextEncoder().encode(payload)));
 return "ym_session="+payload+"."+sig+"; Path=/; Max-Age="+(180*86400)+
  "; HttpOnly; Secure; SameSite=Lax";}
let AUTHRL=new Map();
function authRateHit(key,limit,windowMs){
 const now=Date.now();
 const hits=(AUTHRL.get(key)||[]).filter(t=>now-t<windowMs);
 if(hits.length>=limit){AUTHRL.set(key,hits);return true;}
 hits.push(now);
 if(AUTHRL.size>2000)AUTHRL.clear();
 AUTHRL.set(key,hits);return false;}
function authRateBlocked(key,limit,windowMs){
 const now=Date.now();
 return (AUTHRL.get(key)||[]).filter(t=>now-t<windowMs).length>=limit;}
const clientIp=req=>req.headers.get("cf-connecting-ip")||
 String(req.headers.get("x-forwarded-for")||"").split(",")[0].trim()||"unknown";
let AUTHCACHE={list:null,auth:null};
function authOf(list){if(AUTHCACHE.list===list&&AUTHCACHE.auth)return AUTHCACHE.auth;
 const e=(list||[]).find(x=>x.id===AUTH_ID);
 const auth=(e&&e.auth)||{users:[],settings:{allowSignup:true,maintenance:false}};
 AUTHCACHE={list,auth};return auth;}
async function saveAuth(env,mutate){
 /* serialized with ingest via transactIndex: a copier flush in between
    cannot lose songs, and this cannot lose users (diff rebases user-by-
    user onto a fresher pin instead of overwriting it) */
 let out;
 await transactIndex(env,async cur=>{
  let i=cur.findIndex(x=>x.id===AUTH_ID);
  if(i<0){cur.push({id:AUTH_ID,auth:{users:[],settings:{allowSignup:true,maintenance:false}}});i=cur.length-1;}
  const auth=JSON.parse(JSON.stringify(cur[i].auth||{users:[],settings:{}}));
  out=await mutate(auth);
  auth.users=(auth.users||[]).filter(x=>String(x.email||"").toLowerCase()!=="test@yidmusic.test");
  for(const x of auth.users)x.role=roleOf(x);
  cur[i]={id:AUTH_ID,auth};
  return{data:cur};});
 return out;}
/* 60s in-memory session cache: every media range request re-ran HMAC +
   index + user scan. Positive results only; a disable/maintenance flip
   takes at most 60s to reach a warm colo. */
let AUTHSESS=new Map();
async function currentUser(env,req,ctx){
 const m=(req.headers.get("cookie")||"").match(/ym_session=([^;]+)/);
 if(!m)return null;
 const cached=AUTHSESS.get(m[1]);
 if(cached&&cached.exp>Date.now())return cached.val;
 const [payload,sig]=m[1].split(".");if(!payload||!sig)return null;
 try{const ok=await crypto.subtle.verify("HMAC",await hmacKey(env),ub64u(sig),
   new TextEncoder().encode(payload));if(!ok)return null;
  const d=JSON.parse(new TextDecoder().decode(ub64u(payload)));
  if(!d.uid||d.exp<Date.now())return null;
  let auth=authOf(await idx(env,false,ctx));
  let user=auth.users.find(x=>x.id===d.uid);
  if(!user&&d.email&&d.iat&&Date.now()-d.iat<600000){
    /* signed-in minutes ago, account not yet in this isolate's index:
       trust the signature, refresh in background. After 10 minutes a
       missing user goes through the strict read below, so deletion /
       disabling still takes effect. */
    if(ctx)ctx.waitUntil(refreshIdx(env,false,true).catch(()=>{}));
    user={id:d.uid,email:d.email,name:d.name||"",role:"user"};}
  if(!user){/* another colo may hold a stale index without this user:
     one fresh pinned read (never the preview scrape) before rejecting.
     5s, not 1.5s: the old race returned the stale index and 401'd
     valid sessions intermittently (grey covers, skipped songs). */
    auth=authOf(await idxFresh(env,ctx,5000));
    user=auth.users.find(x=>x.id===d.uid);}
  if(user)user.role=roleOf(user);
  const val=(user&&!user.disabled)?{user,auth}:null;
  if(val){if(AUTHSESS.size>500)AUTHSESS.clear();
    AUTHSESS.set(m[1],{val,exp:Date.now()+60000});}
  return val;
 }catch(e){return null;}}
const pubUser=u=>u?{id:u.id,name:u.name,email:u.email,role:roleOf(u),
 photo:u.photo||null,google:!!u.googleId}:null;
/* who is online now: app heartbeats every 30s; presence kept in worker
   memory + Cache API (per colo, no KV/D1), online = seen in last 2 min */
let ONLINE=new Map();
const PRES_KEY="https://yidmusic-index.internal/presence.json";
async function presenceBeat(ctx,user){
 const now=Date.now();ONLINE.set(user.id,{id:user.id,name:user.name,email:user.email,t:now});
 for(const[k,v]of ONLINE)if(now-v.t>180000)ONLINE.delete(k);
 if(ctx)ctx.waitUntil(caches.default.put(PRES_KEY,new Response(
  JSON.stringify([...ONLINE.values()]),{headers:{"cache-control":"max-age=180"}})).catch(()=>{}));}
async function presenceList(){
 const now=Date.now();const map=new Map(ONLINE);
 try{const c=await caches.default.match(PRES_KEY);
  if(c)for(const v of await c.json())if(!map.has(v.id)||map.get(v.id).t<v.t)map.set(v.id,v);}catch(e){}
 return [...map.values()].filter(v=>now-v.t<120000).sort((x,y)=>y.t-x.t);}
const LOGIN_HTML=`<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>YidMusic — Sign in</title><meta name="description" content="YidMusic — a kosher Jewish music platform. Listen to kosher Jewish songs, albums, weddings and music videos."><meta property="og:title" content="YidMusic"><meta property="og:description" content="YidMusic — a kosher Jewish music platform. Listen to kosher Jewish songs, albums, weddings and music videos."><meta property="og:type" content="website"><meta property="og:site_name" content="YidMusic"><link rel="icon" href="/icon.svg">
<style>*{box-sizing:border-box}body{margin:0;background:#000;color:#fff;
font-family:Roboto,Arial,sans-serif;min-height:100dvh;display:grid;place-items:center;padding:24px}
.card{width:100%;max-width:400px}.logo{display:flex;align-items:center;gap:10px;font-size:26px;margin-bottom:8px}
.play{width:38px;height:38px;border-radius:50%;background:#ff0033;display:grid;place-items:center}
.play svg{width:20px;height:20px;fill:#fff}h1{font-size:30px;margin:18px 0 6px}
.sub{color:#aaa;margin:0 0 26px;line-height:1.5}
.tabs{display:flex;background:#1a1a1a;border-radius:999px;padding:4px;margin-bottom:20px}
.tabs button{flex:1;border:0;background:none;color:#aaa;padding:11px;border-radius:999px;font-size:15px;font-weight:600;cursor:pointer}
.tabs button.on{background:#fff;color:#000}
label{display:block;font-size:13px;color:#aaa;margin:14px 2px 6px}
input{width:100%;background:#1a1a1a;border:1px solid #333;border-radius:12px;color:#fff;
padding:15px 16px;font-size:16px;outline:0}input:focus{border-color:#fff}
.go{width:100%;border:0;background:#fff;color:#000;border-radius:999px;padding:15px;
font-size:16px;font-weight:700;margin-top:24px;cursor:pointer}
.google{width:100%;border:1px solid #333;background:#fff;color:#1f1f1f;border-radius:999px;
padding:14px;font-size:15.5px;font-weight:600;margin-top:14px;cursor:pointer;
display:flex;align-items:center;justify-content:center;gap:10px;text-decoration:none}
.or{display:flex;align-items:center;gap:12px;color:#777;margin:20px 0 4px;font-size:13px}
.or:before,.or:after{content:"";flex:1;border-top:1px solid #2a2a2a}
#err{display:none;background:#3a0d14;color:#ffb4c0;border-radius:12px;padding:12px 14px;margin-top:16px;line-height:1.45}
.hide{display:none}</style></head><body><div class="card">
<div class="logo"><span class="play"><svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg></span>
<span><b>Yid</b> Music</span></div>
<h1 id="ttl">Sign in</h1><p class="sub">YidMusic is a kosher Jewish music platform. Sign in to listen.</p>
<div class="tabs"><button id="tIn" class="on" type="button">Sign in</button>
<button id="tUp" type="button">Create account</button></div>
<form id="f">
<div id="nameWrap" class="hide"><label>Your name</label>
<input id="name" autocomplete="name" maxlength="60" placeholder="Name"></div>
<label>Email</label><input id="email" type="email" autocomplete="email" required placeholder="you@example.com">
<label>Password</label><input id="pw" type="password" autocomplete="current-password" required minlength="6" placeholder="Password">
<button class="go" id="goBtn" type="submit">Sign in</button></form>
<div class="or">or</div>
<a class="google" href="/api/auth/google"><svg width="19" height="19" viewBox="0 0 48 48"><path fill="#FFC107" d="M43.6 20.1H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.9 1.2 8 3l5.7-5.7C34.3 6.1 29.3 4 24 4 13 4 4 13 4 24s9 20 20 20 20-9 20-20c0-1.3-.1-2.6-.4-3.9z"/><path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.9 1.2 8 3l5.7-5.7C34.3 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z"/><path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z"/><path fill="#1976D2" d="M43.6 20.1H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C41 35.1 44 30 44 24c0-1.3-.1-2.6-.4-3.9z"/></svg>
Continue with Google</a>
<div id="err"></div>
<p style="text-align:center;color:#777;font-size:13px;margin-top:22px"><a href="/privacy" style="color:#aaa">Privacy Policy</a> · <a href="/terms" style="color:#aaa">Terms of Service</a></p></div>
<script>
let mode="in";const $=s=>document.querySelector(s);
function setMode(m){mode=m;$("#tIn").classList.toggle("on",m==="in");
 $("#tUp").classList.toggle("on",m==="up");
 $("#nameWrap").classList.toggle("hide",m==="in");
 $("#ttl").textContent=m==="in"?"Sign in":"Create account";
 $("#goBtn").textContent=m==="in"?"Sign in":"Create account";
 $("#pw").autocomplete=m==="in"?"current-password":"new-password";showErr("");}
function showErr(t){const e=$("#err");e.textContent=t;e.style.display=t?"block":"none";}
$("#tIn").onclick=()=>setMode("in");$("#tUp").onclick=()=>setMode("up");
try{if(new URLSearchParams(location.search).get("song"))
 sessionStorage.setItem("ym_share",location.search);}catch(e){}
if(new URLSearchParams(location.search).get("google")==="notsetup")
 showErr("Google sign-in is not set up yet. Sign in with email for now.");
if(new URLSearchParams(location.search).get("google")==="failed")
 showErr("Google sign-in failed. Please try again.");
$("#f").onsubmit=async e=>{e.preventDefault();showErr("");
 $("#goBtn").disabled=true;$("#goBtn").textContent="Please wait…";
 try{const r=await fetch("/api/auth/"+(mode==="in"?"signin":"signup"),
  {method:"POST",headers:{"content-type":"application/json"},
   body:JSON.stringify({name:$("#name").value,email:$("#email").value,password:$("#pw").value})});
  const j=await r.json().catch(()=>({}));
  if(!r.ok)throw new Error(j.error||"Something went wrong. Try again.");
  location.replace("/");
 }catch(x){showErr(x.message);$("#goBtn").disabled=false;
  $("#goBtn").textContent=mode==="in"?"Sign in":"Create account";}};
</script></body></html>`;

/* ---------- real numbers: one definition for every count ----------
   songs = audio singles; videos = music-video singles; weddings =
   distinct wedding groups (never their tracks); albums = distinct
   album groups shown (never their tracks); artists = real singers. */
const PROMO_RE=/discount|% off|\bsale\b|promo|tickets|festival|\bnews\b|election|protest|police|gaza|trump|mayor|food for thought|chanukah discount/i;
/* Singer canonical names (2026-12-29): EN/HE/Yiddish spellings of the same
   singer -> ONE name, so singer pages and albums never split (e.g. Shmuel +
   שמואל, Hershy Bleich + הערשי בלייך). Keys are normA() forms; values are the
   artist-directory heName, except the long-standing Yiddish spellings already shown
   (אברהם פריעד etc.) which stay. Built only from singers evidenced in
   seed.json / Drive album folders / prior ALIAS, matched in the artist directory
   (2597). Unknown names pass through unchanged; 'YidMusic' stays honest. */
const normA=x=>String(x||"").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f\u0591-\u05c7]/g,"").replace(/^(הרב|רבי|rabbi)\s+/,"").replace(/[^a-z0-9\u0590-\u05ff]+/g," ").trim();
const CANON={"duvid feder":"דוד פעדער","דוד פעדער":"דוד פעדער","zanvil weinberger":"זיינוויל וויינבערגער","זאנוויל וויינברגר":"זיינוויל וויינבערגער","abish brodt":"אביש בראדט","אביש בראדט":"אביש בראדט","ahrele samet":"אהר'לע סאמעט","אהר לע סאמעט":"אהר'לע סאמעט","8th day":"להקת יום השמיני","להקת יום השמיני":"להקת יום השמיני","akiva gelb":"עקיבא געלב","עקיבא געלב":"עקיבא געלב","ari samet":"ארי סאמעט","ארי סאמעט":"ארי סאמעט","amram adar":"עמרם אדר","עמרם אדר":"עמרם אדר","ari goldwag":"ארי גולדוואג","ארי גולדוואג":"ארי גולדוואג","ari hill":"ארי היל","ארי היל":"ארי היל","avraham chaim green":"אברהם חיים גרין","אברהם חיים גרין":"אברהם חיים גרין","avraham fried":"אברהם פריעד","אברהם פריד":"אברהם פריעד","avreimi moshkovitz":"אברימי מושקוביץ","אברימי מושקוביץ":"אברימי מושקוביץ","avrum shmuel wieder":"אברהם שמואל ווידער","אברהם שמואל ווידער":"אברהם שמואל ווידער","avrum mordche schwartz":"אברהם מרדכי שווארץ","אברהם מרדכי שווארץ":"אברהם מרדכי שווארץ","avrumi weinberg":"אברומי וינברג","אברומי וינברג":"אברומי וינברג","baruch levine":"ברוך לוין","ברוך לוין":"ברוך לוין","benny friedman":"בני פרידמן","בני פרידמן":"בני פרידמן","beri weber":"בערי וועבער","בערי וועבער":"בערי וועבער","bobov":"באבוב","באבוב":"באבוב","chaim green":"חיים גרין","חיים גרין":"חיים גרין","chaim gold":"חיים גולד","חיים גולד":"חיים גולד","chaim meir erps cme":"חיים מאיר ערפס","חיים מאיר ערפס":"חיים מאיר ערפס","chaim shlomo mayesz":"חיים שלמה מאיעס","חיים שלמה מאיעס":"חיים שלמה מאיעס","chili genuth":"חילי גענוד","חילי גענוד":"חילי גענוד","don stern":"דן שטערן","דן שטערן":"דן שטערן","dovy meisels":"דובי מייזעלס","דובי מייזעלס":"דובי מייזעלס","dudi kalish":"דודי קאליש","דודי קאליש":"דודי קאליש","dudi knopfler":"דודי קנאפלער","דודי קנאפלער":"דודי קנאפלער","duvid pinches roth":"דוד פינחס ראטה","דוד פינחס ראטה":"דוד פינחס ראטה","hanan ben ari":"חנן בן ארי","חנן בן ארי":"חנן בן ארי","harel tal":"הראל טל","הראל טל":"הראל טל","hershy weinberger":"הערשי וויינבערגער","הערשי וויינבערגער":"הערשי וויינבערגער","isaac honig":"אייזיק האניג","אייזיק האניג":"אייזיק האניג","joey newcomb":"יוסף ניוקומב","יוסף ניוקומב":"יוסף ניוקומב","leiby moskowitz":"לייבי מאשקאוויטש","לייבי מאשקאוויטש":"לייבי מאשקאוויטש","leiby wieder":"לייבי ווידער","לייבי ווידער":"לייבי ווידער","levy falkowitz":"לוי פאלקאוויטש","לוי פאלקאוויטש":"לוי פאלקאוויטש","lipa schmeltzer":"ליפא שמעלצער","ליפא שמעלצר":"ליפא שמעלצער","matt dubb":"מאט דאב","מאט דאב":"מאט דאב","menachem moskowitz":"מנחם מאשקאוויטש","מנחם מאשקאוויטש":"מנחם מאשקאוויטש","mendel roth":"מענדל ראטה","מענדל ראטה":"מענדל ראטה","mendy weiss":"מענדי ווייס","מענדי ווייס":"מענדי ווייס","michoel schnitzler":"מיכאל שניצלער","מיכאל שניצלר":"מיכאל שניצלער","moshe damen":"משה דמן","משה דמן":"משה דמן","moshe eisenberg":"משה אייזנבערג","משה אייזנבערג":"משה אייזנבערג","moshe goldman":"משה גאלדמאן","משה גאלדמאן":"משה גאלדמאן","moshe klein":"משה קליין","משה קליין":"משה קליין","moshe laufer":"משה לאופר","משה לאופר":"משה לאופר","moshe shtekel":"משה שטעקל","משה שטעקל":"משה שטעקל","moshi mendelson":"מוישי מנדלסון","מוישי מנדלסון":"מוישי מנדלסון","moshe tischler":"משה טישלר","משה טישלר":"משה טישלר","moshy kraus":"משה קרויס","משה קרויס":"משה קרויס","motty ilowitz":"מאטי אילאוויטש","מאטי אילאוויטש":"מאטי אילאוויטש","motty atias":"מאטי אטיאס","מאטי אטיאס":"מאטי אטיאס","naftali blumenthal":"נפתלי בלומנטל","נפתלי בלומנטל":"נפתלי בלומנטל","nussy fuchs":"נותי פוקס","נותי פוקס":"נותי פוקס","pini einhorn":"פיני איינהורן","פיני איינהורן":"פיני איינהורן","satmar":"סאטמאר","סאטמאר":"סאטמאר","shai abramson":"שי אברמסון","שי אברמסון":"שי אברמסון","shimmy engel":"שמעי ענגעל","שמעי ענגעל":"שמעי ענגעל","shir v shevach":"שיר ושבח","שיר ושבח":"שיר ושבח","shloime gertner":"שלומי גערטנער","שלומי גרטנר":"שלומי גערטנער","shlomo yakov weber":"שלמה יעקב וועבער","שלמה יעקב וועבער":"שלמה יעקב וועבער","shmuel":"שמואל","שמואל":"שמואל","shmueli ungar":"שמואלי אונגאר","שמילי אונגר":"שמואלי אונגאר","shmulik sukkot":"שמוליק סוכות","שמוליק סוכות":"שמוליק סוכות","shulem saal":"שלום סאאל","שלום סאאל":"שלום סאאל","sruly green":"שרולי גרין","שרולי גרין":"שרולי גרין","tzali gold":"בצלאל גאלד","בצלאל גאלד":"בצלאל גאלד","velvel feldman":"וועלוול פעלדמאן","וועלוול פעלדמאן":"וועלוול פעלדמאן","yaakov shwekey":"יעקב שוואקי","יעקב שוואקי":"יעקב שוואקי","yakov yitzchok weingarten":"יעקב יצחק וויינגארטן","יעקב יצחק וויינגארטן":"יעקב יצחק וויינגארטן","yanki rothschild":"יענקי רוטשילד","יענקי רוטשילד":"יענקי רוטשילד","yechiel schron":"יחיאל שראן","יחיאל שראן":"יחיאל שראן","yehuda green":"יהודה גרין","יהודה גרין":"יהודה גרין","yermie damen":"ירמי דמן","ירמי דמן":"ירמי דמן","yiddish nachas":"אידיש נחת","אידיש נחת":"אידיש נחת","yidi bialostozky":"יודי ביאלוסטוצקי","יודי ביאלוסטוצקי":"יודי ביאלוסטוצקי","yissocher gutman":"יששכר גוטמאן","יששכר גוטמאן":"יששכר גוטמאן","yoel binyamin weiss":"יואל בנימין ווייס","יואל בנימין ווייס":"יואל בנימין ווייס","yoeli klein":"יואלי קליין","יואלי קליין":"יואלי קליין","yoely lebovits":"יואלי לעבאוויטש","יואלי לעבאוויטש":"יואלי לעבאוויטש","yonason schwartz":"יונתן שווארץ","יונתן שווארץ":"יונתן שווארץ","yoni z":"יוני זיגלבוים","יוני זיגלבוים":"יוני זיגלבוים","yosef zev braver":"יוסף זאב בראווער","יוסף זאב בראווער":"יוסף זאב בראווער","yossi desser":"יוסי דעססער","יוסי דעססער":"יוסי דעססער","zusha":"זושא","זושא":"זושא","nachman fuchs":"נחמן פוקס","נחמן פוקס":"נחמן פוקס","gershy schwarcz":"גערשי שווארץ","גערשי שווארץ":"גערשי שווארץ","yakov shlomo gross":"יעקב שלמה גראס","יעקב שלמה גראס":"יעקב שלמה גראס","hershel rosenberg":"הערשל ראזענבערג","הערשל ראזענבערג":"הערשל ראזענבערג","thank you hashem tyh":"טנקיו השם","טנקיו השם":"טנקיו השם","cheskie weisz":"משה יחזקי' ווייס","משה יחזקי ווייס":"משה יחזקי' ווייס","chaim mordche feuerwerker":"חיים מרדכי פייערווערגער","חיים מרדכי פייערווערגער":"חיים מרדכי פייערווערגער","mendy twerski":"מענדי טווערסקי","מענדי טווערסקי":"מענדי טווערסקי","yossi lauber":"יוסי לויבער","יוסי לויבער":"יוסי לויבער","yiddishe velt":"אידישע וועלט","אידישע וועלט":"אידישע וועלט","shmili landau":"שמילי לאנדא","שמילי לאנדא":"שמילי לאנדא","shmuel dovid landau":"שמואל דוד לאנדא","שמואל דוד לאנדא":"שמואל דוד לאנדא","gershy israeli":"גרשי ישראלי","גרשי ישראלי":"גרשי ישראלי","kalmey schwartz":"קלמי שווארץ","קלמי שווארץ":"קלמי שווארץ","dovid rotberg":"דוד רוטברג","דוד רוטברג":"דוד רוטברג","duvid schwarcz":"דוד שווארץ","דוד שווארץ":"דוד שווארץ","dj farbreng":"די ג'יי פארברענג","די ג יי פארברענג":"די ג'יי פארברענג","berel faiden":"בערל פיידן","בערל פיידן":"בערל פיידן","mordechai v landau":"מרדכי וואלף לאנדא","מרדכי וואלף לאנדא":"מרדכי וואלף לאנדא","hershy bleich":"הערשי בלייך","הערשי בלייך":"הערשי בלייך","thank you hashem":"טנקיו ה","טנקיו ה":"טנקיו ה","heedy rosenberg":"הידי רוזנברג","הידי רוזנברג":"הידי רוזנברג","lazer weinstock":"אליעזר וויינשטאק","אליעזר וויינשטאק":"אליעזר וויינשטאק","avrumy holczler":"אברמי האלצלער","אברמי האלצלער":"אברמי האלצלער","laybi daitsch":"לייבי דייטש","לייבי דייטש":"לייבי דייטש","shmaya klein":"שמעי' קליין","שמעי קליין":"שמעי' קליין","chananya rotenberg":"חנניה רוטנברג","חנניה רוטנברג":"חנניה רוטנברג","roimemu choir":"מקהלת רוממו","מקהלת רוממו":"מקהלת רוממו","akiva elbogen":"עקיבא עלבויגן","עקיבא עלבויגן":"עקיבא עלבויגן","tyh boys":"ילדי טנקיו ה","ילדי טנקיו ה":"ילדי טנקיו ה","mareches satmar":"מערכת סאטמאר","מערכת סאטמאר":"מערכת סאטמאר","sendy oppman":"סנדי אופמן","סנדי אופמן":"סנדי אופמן","nachman cohen":"נחמן כהן","נחמן כהן":"נחמן כהן","אברהם פריעד":"אברהם פריעד","זיינוויל וויינבערגער":"זיינוויל וויינבערגער","motti steinmetz":"מאטי שטיינמענץ","מאטי שטיינמענץ":"מאטי שטיינמענץ","mordechai werdyger":"מרדכי ווערדיגער","מרדכי ווערדיגער":"מרדכי ווערדיגער","ליפא שמעלצער":"ליפא שמעלצער","שלומי גערטנער":"שלומי גערטנער","avrumi kalish":"אברמי קאליש","אברמי קאליש":"אברמי קאליש","מיכאל שניצלער":"מיכאל שניצלער","שמואלי אונגאר":"שמואלי אונגאר","levy falkowitz meilech braunstein the shira":"לוי פאלקאוויטש","motti ilowitz":"מאטי אילאוויטש"};
/* same singer parsing as app.html clean(), so server and phone agree */
function cleanArtists(x){
 let t=noLinks(String(x.title||"").replace(/🎧/g," ").replace(/📝.*$/s,"").replace(/Credit:.*$/s,""));
 let a="";
 const mm=String(x.text||"").match(/🎙\s*#?([^\s💿📀✍🎧]+(?:_[^\s💿📀✍🎧]+)*)/);
 if(t.includes("•")){const p=t.split("•");a=p.slice(1).join("•").trim();t=p[0].trim();}
 if(mm&&!a)a=mm[1].replace(/_/g," ");
 let arts=(x.artists&&x.artists.length?x.artists:[a||"YidMusic"])
  .flatMap(v=>String(v).replace(/_/g," ").split(/\s+(?:&|ft\.?|feat\.?|~|x)\s+/i))
  .map(v=>v.trim().replace(/^הרב\s+/,"")).filter(Boolean).map(v=>CANON[normA(v)]||v);
 arts=[...new Set(arts.map(noLinks).filter(Boolean))];
 if(!arts.length)arts=["YidMusic"];
 if(arts.length===1&&arts[0]==="YidMusic"&&!a&&t.includes(" - ")){
  const p=t.split(" - "),last=p[p.length-1].trim();
  if(last&&last.length>2&&last.length<45&&!/\d{4}|wedding|חתונה/i.test(last))arts=[last];}
 return arts;}
const isWedItem=x=>String(x.id).startsWith(SRC.wed+"/")||
 WED2RE.test(String(x.id));
function wedKey(x,arts){
 const m=String(x.id).match(/^(.+\/\d+)-\d+$/);
 if(m)return "zip|"+m[1];
 return (arts&&arts[0]||"YidMusic")+"|"+String(x.date||"").slice(0,10);}
const isBroken=x=>x.broken||(!x.video&&!/\-\d+$/.test(String(x.id))&&(x.size||0)>20971520);
/* lyrics-kind / lyrics-source entries stay in the index (not deleted)
   but are never public songs and never counted */
const isLyrics=x=>x.kind==="lyrics"||String(x.id).startsWith(SRC.lyrics+"/");
/* Clean placeholder cover (2026-12-29 cover source-link audit): coverSVG
   was called but never defined, so every coverless song 500'd. This is
   also what source-branded covers are replaced with -- artist initials
   on a gradient, no source name/link anywhere. */
const escXml=s=>String(s||"").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
function coverSVG(song,id){
 const artist=noLinks(song&&(song.artist||(song.artists||[])[0]))||"YidMusic";
 const name=artist!=="YidMusic"?artist:cleanTitle(song&&song.title);
 const initials=name.split(/\s+/).filter(Boolean).slice(0,2).map(w=>w[0]).join("").toUpperCase()||"Y";
 let h=0;const key=String(id||name);
 for(let i=0;i<key.length;i++)h=(Math.imul(h,31)+key.charCodeAt(i))>>>0;
 const grads=[["#17171a","#3a3a3e"],["#1a1a1c","#444448"],["#141416","#333338"]];
 const g=grads[h%grads.length];
 return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${g[0]}"/><stop offset="1" stop-color="${g[1]}"/></linearGradient></defs><rect width="512" height="512" fill="url(#g)"/><circle cx="256" cy="212" r="108" fill="rgba(255,255,255,0.16)"/><text x="256" y="250" text-anchor="middle" font-family="system-ui,-apple-system,Segoe UI,Roboto,sans-serif" font-size="96" font-weight="700" fill="#ffffff">${escXml(initials)}</text><text x="256" y="398" text-anchor="middle" font-family="system-ui,-apple-system,Segoe UI,Roboto,sans-serif" font-size="34" font-weight="600" fill="rgba(255,255,255,0.92)">${escXml(name.slice(0,28))}</text></svg>`;}
/* Covers with the source baked into the picture must never be served
   (owner order: source never visible anywhere). Audit 2026-12-29:
   - every wedding-feed cover is the blue template with the
     feed logo + source link (341 visible tracks; the
     other 35 had no cover at all and 500'd), zip tracks and singles;
   - old feed video thumbs (msg <1000, 2023) mostly carry a
     "Hasidic on the media service" watermark in the frame.
   For these, /api/cover skips cover_file_id and the cover URL and
   serves the clean artist image, else the placeholder above. */
/* Raster placeholder: native image loaders (Coil/ExoPlayer artwork) do
   not decode SVG by default, so the old SVG placeholder showed as a
   grey box in the app. 256x256 gradient PNG, hue seeded by song id so
   coverless songs are distinct, built with CompressionStream. */
const _crcT=(()=>{const t=new Int32Array(256);for(let n=0;n<256;n++){let c=n;
 for(let k=0;k<8;k++)c=c&1?0xedb88320^(c>>>1):c>>>1;t[n]=c;}return t;})();
function _crc32(buf){let c=-1;for(let i=0;i<buf.length;i++)
 c=_crcT[(c^buf[i])&255]^(c>>>8);return (c^-1)>>>0;}
function _pngChunk(type,data){const out=new Uint8Array(12+data.length);
 const dv=new DataView(out.buffer);dv.setUint32(0,data.length);
 out.set(new TextEncoder().encode(type),4);out.set(data,8);
 dv.setUint32(8+data.length,_crc32(out.subarray(4,8+data.length)));return out;}
let _PH=null;
async function coverPNG(song,id){
 if(_PH)return _PH;
 const W=128,raw=new Uint8Array(W*(1+W*3));
 for(let y=0;y<W;y++){const o=y*(1+W*3);raw[o]=0;
  for(let x=0;x<W;x++){const t=(x+y)/(2*W),dx=x-64,dy=y-53,d2=dx*dx+dy*dy;
   const ring=(d2>27*27&&d2<34*34)?26:0;
   const disc=d2<27*27?14:0;
   const v=Math.min(255,Math.round(23+(58-23)*t)+ring+disc);
   raw[o+1+x*3]=v;raw[o+2+x*3]=v;raw[o+3+x*3]=Math.min(255,v+3);}}
 const cs=new CompressionStream("deflate");
 const idat=new Uint8Array(await new Response(
   new Blob([raw]).stream().pipeThrough(cs)).arrayBuffer());
 const ihdr=new Uint8Array(13);const dv=new DataView(ihdr.buffer);
 dv.setUint32(0,W);dv.setUint32(4,W);ihdr[8]=8;ihdr[9]=2;
 const sig=new Uint8Array([137,80,78,71,13,10,26,10]);
 const parts=[sig,_pngChunk("IHDR",ihdr),_pngChunk("IDAT",idat),
   _pngChunk("IEND",new Uint8Array(0))];
 const out=new Uint8Array(parts.reduce((a,c)=>a+c.length,0));let off=0;
 for(const c of parts){out.set(c,off);off+=c.length;}
 _PH=out;return out;}
function sniffImg(buf,fallback){
 if(buf&&buf.length>11){
  if(buf[0]===0xff&&buf[1]===0xd8)return"image/jpeg";
  if(buf[0]===0x89&&buf[1]===0x50)return"image/png";
  if(buf[0]===0x47&&buf[1]===0x49)return"image/gif";
  if(buf[0]===0x52&&buf[8]===0x57&&buf[9]===0x45)return"image/webp";}
 return fallback&&String(fallback).startsWith("image/")?fallback:"image/jpeg";}
async function imgResponse(f,extra){
 const buf=new Uint8Array(await f.arrayBuffer());
 if(!buf.length)return null;
 return new Response(buf,{headers:{"content-type":
   sniffImg(buf,f.headers.get("content-type")),
  "cache-control":"public,max-age=604800,immutable",...(extra||{})}});}
function sourceCoverBlocked(song){
 const id=String((song&&song.id)||"");
 if(id.startsWith(SRC.wed+"/"))return true;
 const m=id.match(new RegExp("^"+SRC.jew+"/(\\\\d+)$"));
 if(m&&song.kind==="video"&&+m[1]<1000)return true;
 return false;}
/* One cleaned title/artist for every client (2026-12-29 API audit):
   /api/songs used to send the RAW artist, so the app split singers the
   website had merged (CANON) and grouped albums by raw artist+album
   including album:null -- 984 "albums" titled null vs the website 215.
   Now the server sends the same cleaned title + canonical artists the
   website clean() produced, plus explicit album/wedding grouping. */
function cleanTitleArtist(x){
 const arts=cleanArtists({title:cleanTitle(x.title),text:cleanText(x.text),artists:x.artists});
 let t=noLinks(String(x.title||"").replace(/🎧/g," ").replace(/📝.*$/s,"").replace(/Credit:.*$/s,""));
 if(t.includes("•"))t=t.split("•")[0].trim();
 if(!t||/^yidmusic$/i.test(t))
  t=(String(x.text||"").split("\\n").map(v=>noLinks(v))
     .find(v=>v&&v.length>2&&!/^yidmusic$/i.test(v))||"Song").slice(0,80);
 if(arts.length===1&&arts[0]==="YidMusic"&&t.includes(" - ")){
  const parts=t.split(" - "),last=parts[parts.length-1].trim();
  if(last&&last.length>2&&last.length<45&&!/\d{4}|wedding|חתונה/i.test(last))
   t=parts.slice(0,-1).join(" - ").trim();}
 t=t.replace(/\s+/g," ").trim().slice(0,120);
 return{title:t||"Song",artists:arts,artist:arts[0]};}
const _yearFmt=new Intl.DateTimeFormat("en-US",
 {timeZone:"America/New_York",year:"numeric"});
const _yearCache=new Map();
const yearOf=x=>{if(!x.date)return"";
 const k=String(x.date).slice(0,10);let y=_yearCache.get(k);
 if(y===undefined){y=_yearFmt.format(new Date(x.date));
  if(_yearCache.size>4000)_yearCache.clear();_yearCache.set(k,y);}
 return y;};
/* Album/wedding groups exactly as counted: albums = real named albums
   (any size) + singer+year groups of >=3 audio singles with a real
   singer; weddings = zip group, else singer+day. Never album:null. */
let _groupCache={list:null,len:-1,val:null};
function catalogGroups(list){
 if(_groupCache.list===list&&_groupCache.len===list.length&&_groupCache.val)
  return _groupCache.val;
 const items=list.filter(x=>(x.video||x.file_id)&&!isBroken(x)&&!isLyrics(x)
   &&!String(x.id).startsWith(SRC.links+"/"));
 const alb=new Map(),wed=new Map(),caOf=new Map();
 for(const x of items){
  const ca=cleanTitleArtist(x);caOf.set(x.id,ca);
  if(isWedItem(x)){
   const rawK=wedKey(x,ca.artists);
   const k=rawK.startsWith("zip|")?"zip|"+tok(rawK):rawK;
   if(!wed.has(k))wed.set(k,{key:k,artist:ca.artist,
     day:String(x.date||"").slice(0,10),list:[],cap:""});
   const w=wed.get(k);w.list.push(x);
   if(!w.cap)w.cap=(cleanText(x.text).split("\\n")[0]||"").slice(0,70);
   continue;}
  if(x.kind==="video"||ca.artist==="YidMusic")continue;
  const real=!!x.album,y=yearOf(x);
  const k=real?ca.artist+"|album|"+noLinks(x.album):ca.artist+"|"+y;
  if(!alb.has(k))alb.set(k,{key:k,real,
    name:real?noLinks(x.album):ca.artist+(y?" • "+y:""),
    artist:ca.artist,year:y?+y:null,list:[],recent:0});
  const a=alb.get(k);a.list.push(x);
  a.recent=Math.max(a.recent,x.added||0,Date.parse(x.date)||0);}
 const albums=[...alb.values()].filter(a=>a.real||a.list.length>=3)
  .sort((a,b)=>b.recent-a.recent||b.list.length-a.list.length);
 const albumOf=new Map();
 for(const a of albums)for(const x of a.list)albumOf.set(x.id,a);
 const weddings=[...wed.values()].map(w=>({...w,
   name:(w.cap&&/wedding|חתונה/i.test(w.cap)?noLinks(w.cap)
     :w.artist+" Wedding")+(w.day?" • "+w.day:""),
   recent:Math.max(...w.list.map(x=>x.added||0,0),
     ...w.list.map(x=>Date.parse(x.date)||0))}))
  .sort((a,b)=>b.recent-a.recent);
 const weddingOf=new Map();
 for(const w of weddings)for(const x of w.list)weddingOf.set(x.id,w);
 const val={albums,albumOf,weddings,weddingOf,caOf};
 _groupCache={list,len:list.length,val};return val;}
/* Cover backfill resolver (2026-12-30): a song with no usable own cover
   used to fall straight to a colored initial block even when its album,
   its wedding, or its singer had a real picture elsewhere in the
   catalog. Resolution order, computed once per catalog list:
   own cover -> same album cover -> same wedding cover -> singer photo
   (from any of that singer's songs) -> same singer + same year cover
   -> neutral placeholder. Blocked/source-branded covers never count
   as own. cover_kind in /api/songs tells clients which rung served. */
const ownCover=x=>!!x&&!sourceCoverBlocked(x)&&!!(x.cover_file_id
 ||(x.cover&&/^https:\/\//.test(x.cover)
   &&!String(x.cover).includes("emoji")));
const photoForName=x=>x&&x.artist_img&&/^https:\/\//.test(x.artist_img)
 ?(x.artist_img_for
   ?(CANON[normA(x.artist_img_for)]||noLinks(x.artist_img_for)):null):null;
let _coverCache={list:null,len:-1,val:null};
function coverIndex(list){
 if(_coverCache.list===list&&_coverCache.len===list.length&&_coverCache.val)
  return _coverCache.val;
 const groups=catalogGroups(list);
 const items=list.filter(x=>(x.video||x.file_id)&&!isBroken(x)&&!isLyrics(x)
   &&!String(x.id).startsWith(SRC.links+"/"));
 const photo=new Map(),photoLoose=new Map(),albumOwn=new Map(),
  wedOwn=new Map(),realAlbumOwn=new Map(),ownByArtistYear=new Map(),
  ownByArtist=new Map();
 for(const x of items){
  const ca=groups.caOf.get(x.id)||cleanTitleArtist(x);
  const pf=photoForName(x);
  if(pf&&!photo.has(pf))photo.set(pf,x);
  if(pf&&ca.artists.length===1&&ca.artists[0]!=="YidMusic"
     &&!photo.has(ca.artists[0]))photo.set(ca.artists[0],x);
  else if(x.artist_img&&/^https:\/\//.test(x.artist_img)&&!pf)
   for(const a of ca.artists)
    if(a!=="YidMusic"&&!photoLoose.has(a))photoLoose.set(a,x);
  if(!ownCover(x))continue;
  const alb=groups.albumOf.get(x.id);
  if(alb&&!albumOwn.has(alb.key))albumOwn.set(alb.key,x);
  const wed=groups.weddingOf.get(x.id);
  if(wed&&!wedOwn.has(wed.key))wedOwn.set(wed.key,x);
  if(x.album){const k=ca.artist+"|album|"+noLinks(x.album);
   if(!realAlbumOwn.has(k))realAlbumOwn.set(k,x);}
  if(!isWedItem(x)&&x.kind!=="video")
   for(const a of ca.artists){const k=a+"|"+String(x.date||"").slice(0,4);
    if(a!=="YidMusic"&&!ownByArtistYear.has(k))ownByArtistYear.set(k,x);
    if(a!=="YidMusic"&&!ownByArtist.has(a))ownByArtist.set(a,x);}}
 /* Wedding credits name the whole production ("Singer Choir
    Production"), so exact singer lookup misses; match the leading
    singer name against known singer photos/covers instead. */
 const lead=new Map();
 const addLead=(prefix,kind,song)=>{const pp=normA(prefix);
  if(!pp||pp.split(" ").length<2)return;
  const f=pp.split(" ")[0];
  if(!lead.has(f))lead.set(f,[]);
  lead.get(f).push({p:pp,kind,song});};
 for(const [name,song] of photo)addLead(name,"artist",song);
 for(const [name,song] of ownByArtist)addLead(name,"related",song);
 for(const k in CANON){const v=CANON[k];
  if(photo.has(v))addLead(k,"artist",photo.get(v));
  else if(ownByArtist.has(v))addLead(k,"related",ownByArtist.get(v));}
 for(const arr of lead.values())
  arr.sort((a,b)=>b.p.length-a.p.length
   ||(a.kind==="artist"?0:1)-(b.kind==="artist"?0:1));
 const resolve=new Map();
 for(const x of items){
  const ca=groups.caOf.get(x.id)||cleanTitleArtist(x);
  let r=null;
  if(ownCover(x))r={kind:"own",song:x};
  if(!r){const alb=groups.albumOf.get(x.id);
   if(alb&&albumOwn.has(alb.key))r={kind:"album",song:albumOwn.get(alb.key)};}
  if(!r&&x.album&&realAlbumOwn.has(ca.artist+"|album|"+noLinks(x.album)))
   r={kind:"album",song:realAlbumOwn.get(ca.artist+"|album|"+noLinks(x.album))};
  if(!r){const wed=groups.weddingOf.get(x.id);
   if(wed&&wedOwn.has(wed.key))r={kind:"wedding",song:wedOwn.get(wed.key)};}
  if(!r)for(const a of ca.artists)
   if(photo.has(a)){r={kind:"artist",song:photo.get(a)};break;}
  if(!r)for(const a of ca.artists)
   if(photoLoose.has(a)){r={kind:"artist",song:photoLoose.get(a)};break;}
  if(!r)for(const a of ca.artists){const k=a+"|"+String(x.date||"").slice(0,4);
    if(ownByArtistYear.has(k)){r={kind:"related",song:ownByArtistYear.get(k)};break;}}
  if(!r)for(const a of ca.artists)
   if(ownByArtist.has(a)){r={kind:"related",song:ownByArtist.get(a)};break;}
  if(!r){const a0=normA(ca.artist);
   for(const c of lead.get(a0.split(" ")[0])||[])
    if(a0===c.p||a0.startsWith(c.p+" ")){r={kind:c.kind,song:c.song};break;}}
  resolve.set(x.id,r||{kind:"placeholder",song:null});}
 const val={groups,photo,photoLoose,resolve};
 _coverCache={list,len:list.length,val};return val;}
function groupCoverInfo(list,all){
 const ci=all?coverIndex(all):null;
 const pick=list.find(x=>ownCover(x))
   ||(ci?list.find(x=>{const r=ci.resolve.get(x.id);
       return r&&r.kind!=="placeholder";}):null)
   ||list[0];
 if(!pick)return{url:null,kind:"placeholder"};
 const r=ci?ci.resolve.get(pick.id):null;
 return{url:"/api/cover/"+tok(pick.id)+"?v=9",
  kind:r?r.kind:(ownCover(pick)?"own":"placeholder")};}
function groupCover(list,all){return groupCoverInfo(list,all).url;}
function realCounts(list){
 const items=list.filter(x=>(x.video||x.file_id)&&!isBroken(x)&&!isLyrics(x)&&!String(x.id).startsWith(SRC.links+"/"));
 let songs=0,videos=0,otherVideos=0,weddingTracks=0;
 const wed=new Set(),artists=new Set(),alb=new Map();
 for(const x of items){
  const arts=cleanArtists({title:cleanTitle(x.title),text:cleanText(x.text),artists:x.artists});
  for(const a of arts)if(a!=="YidMusic")artists.add(a);
  if(isWedItem(x)){weddingTracks++;wed.add(wedKey(x,arts));continue;}
  if(x.kind==="video"){
   if(arts[0]!=="YidMusic"&&!PROMO_RE.test(cleanTitle(x.title)))videos++;
   else otherVideos++;
   continue;}
  songs++;
  if(arts[0]!=="YidMusic"){
   const y=x.date?new Intl.DateTimeFormat("en-US",{timeZone:"America/New_York",year:"numeric"}).format(new Date(x.date)):"";
   const k=x.album?arts[0]+"|album|"+x.album:arts[0]+"|"+y;alb.set(k,(alb.get(k)||0)+1);}}
 let albums=0;for(const [k,n] of alb)if(k.includes("|album|")||n>=3)albums++;
 return{total:items.length,playable:items.length,songs,videos,otherVideos,
  weddings:wed.size,weddingTracks,albums,artists:artists.size,
  newest:items.length?[...items].sort((a,b)=>(Date.parse(b.date)||0)-(Date.parse(a.date)||0))[0].date:null};}

/* public legal pages (Google OAuth branding needs reachable homepage/privacy/terms) */
const legalPage=(title,body)=>`<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>${title} — YidMusic</title><meta name="description" content="YidMusic — a kosher Jewish music platform. Listen to kosher Jewish songs, albums, weddings and music videos."><link rel="icon" href="/icon.svg">
<style>body{margin:0;background:#000;color:#eee;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;line-height:1.6}
main{max-width:760px;margin:0 auto;padding:32px 20px 64px}h1{font-size:28px}h2{font-size:19px;margin-top:28px}
a{color:#ff4d6d}.mut{color:#aaa;font-size:14px}</style></head><body><main>
<p><a href="/">← YidMusic</a></p><h1>${title}</h1>${body}
<p class="mut">Questions? Contact <a href="mailto:Yidplusmedia@gmail.com">Yidplusmedia@gmail.com</a>.</p>
</main></body></html>`;
const PRIVACY_HTML=legalPage("Privacy Policy",`
<p class="mut">Last updated: December 29, 2026</p>
<p>YidMusic is a kosher Jewish music platform. This page explains what information we collect and how we use it.</p>
<h2>Information we collect</h2>
<p>When you create an account we collect your name and email address. If you sign in with Google, Google shares your name, email address, and profile picture with us so we can create and secure your account; we do not receive your Google password and we do not access your Gmail, Drive, or other Google data.</p>
<p>We also store your library activity inside YidMusic, such as liked songs, playlists, downloads, and listening history, so the service works across your devices. Basic technical information (such as device type and sign-in times) is kept to run and protect the service.</p>
<h2>How we use it</h2>
<p>We use this information only to provide YidMusic: signing you in, showing your library, remembering your preferences, and keeping accounts secure. We do not sell your personal information, and we do not use it for advertising.</p>
<h2>Sharing</h2>
<p>We do not share your personal information with third parties except the service providers needed to run YidMusic (for example, hosting and sign-in providers), or when required by law.</p>
<h2>Your choices</h2>
<p>You can ask us to delete your account and its data at any time by emailing us. Deleting your account removes your sign-in and library data from YidMusic.</p>
<h2>Children</h2>
<p>YidMusic is not directed at children under 13, and we do not knowingly collect their personal information.</p>
<h2>Changes</h2>
<p>If this policy changes, the updated version will be posted on this page.</p>`);
const TERMS_HTML=legalPage("Terms of Service",`
<p class="mut">Last updated: December 29, 2026</p>
<p>By using YidMusic you agree to these terms.</p>
<h2>The service</h2>
<p>YidMusic is a kosher Jewish music platform. It lets signed-in users listen to music and videos, build playlists, and save favorites. You need an account to enter, and you are responsible for keeping your sign-in secure and for activity under your account.</p>
<h2>Acceptable use</h2>
<p>Use YidMusic for personal listening only. Do not misuse the service: no attempting to break security, overload the service, access other users' accounts, or use the service for anything unlawful.</p>
<h2>Content</h2>
<p>Music and videos on YidMusic belong to their respective owners. Listening on YidMusic does not give you ownership or redistribution rights in that content.</p>
<h2>Accounts</h2>
<p>We may suspend or close accounts that break these terms. You may stop using YidMusic and ask us to delete your account at any time.</p>
<h2>Availability</h2>
<p>YidMusic is provided as-is. We work to keep it running but do not guarantee it will always be available or error-free, and features may change.</p>
<h2>Changes</h2>
<p>If these terms change, the updated version will be posted on this page. Continuing to use YidMusic after a change means you accept the new terms.</p>`);

export default{async fetch(req,env,ctx){
 const u=new URL(req.url);

 /* sign-in gate: without sign-in nobody enters at all */
 const internal=!!env.INGEST_SECRET&&req.headers.get("x-secret")===env.INGEST_SECRET;
 const openPath=u.pathname==="/icon.svg"||u.pathname==="/manifest.json"||u.pathname==="/sw.js"||
  u.pathname==="/privacy"||u.pathname==="/terms"||
  u.pathname==="/api/status"||u.pathname.startsWith("/api/auth/");
 if(u.pathname==="/privacy"||u.pathname==="/terms")
   return new Response(u.pathname==="/privacy"?PRIVACY_HTML:TERMS_HTML,
     {headers:{"content-type":"text/html;charset=utf-8","cache-control":"no-cache"}});
 let me=null;
 if(!openPath&&!internal){
   me=await currentUser(env,req,ctx);
   if(!me){
     if(u.pathname.startsWith("/api/"))
       return Response.json({error:"sign in required"},{status:401,headers:{"cache-control":"no-store"}});
     return new Response(LOGIN_HTML,{headers:{"content-type":"text/html;charset=utf-8","cache-control":"no-store"}});}
   const st=me.auth.settings||{};
   if(st.maintenance&&!isVerifiedAdmin(me.user)&&u.pathname!=="/api/auth/me")
     return Response.json({error:"YidMusic is closed for a short time. Please try again later."},
      {status:503,headers:{"cache-control":"no-store"}});
 }
 if(u.pathname.startsWith("/api/auth/")||u.pathname==="/api/me/data"||
    u.pathname==="/api/presence"||u.pathname==="/api/feedback"||u.pathname==="/api/comments"||
    u.pathname.startsWith("/api/admin/")){
   const json=(o,s=200,h={})=>Response.json(o,{status:s,headers:{"cache-control":"no-store",...h}});
   if(u.pathname==="/api/auth/me"){
     const cur=me||await currentUser(env,req,ctx);
     const auth=cur?cur.auth:authOf(await idx(env,false,ctx));
     return json({user:pubUser(cur&&cur.user),
       data:cur?(cur.user.data||null):null,
       google:!!env.GOOGLE_CLIENT_ID,
       allowSignup:(auth.settings||{}).allowSignup!==false||!auth.users.length});}
   if(u.pathname==="/api/auth/signout"&&req.method==="POST"){
     const cur=await currentUser(env,req,ctx);
     if(cur)ONLINE.delete(cur.user.id);
     return json({ok:true},200,{"set-cookie":
       "ym_session=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax"});}
   if((u.pathname==="/api/auth/signup"||u.pathname==="/api/auth/signin")&&req.method==="POST"){
     const body=await req.json().catch(()=>({}));
     const email=String(body.email||"").trim().toLowerCase();
     const pw=String(body.password||"");
     if(!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email))return json({error:"Enter a real email address."},400);
     if(pw.length<6)return json({error:"Password must be at least 6 characters."},400);
     if(u.pathname==="/api/auth/signup"){
       if(authRateHit("signup|"+clientIp(req),30,3600000))
         return json({error:"Too many new accounts from here. Please wait a little."},429);
       const name=String(body.name||"").trim().slice(0,60)||email.split("@")[0];
       const hp=await hashPw(pw);
       let made=null,err=null;
       try{await saveAuth(env,auth=>{
         if(auth.users.some(x=>x.email===email)){err="This email already has an account. Sign in instead.";return;}
         if(isAdminEmail(email)){
           err="This email is reserved. Use Continue with Google to sign in.";return;}
         if((auth.settings||{}).allowSignup===false){
           err="New accounts are closed right now.";return;}
         made={id:"u"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
           name,email,salt:hp.salt,hash:hp.hash,created:Date.now(),lastLogin:Date.now(),
           role:"user"};
         auth.users.push(made);});}
       catch(e){return json({error:"Please try again in a moment."},503);}
       if(err)return json({error:err},400);
       return json({ok:true,user:pubUser(made)},200,
         {"set-cookie":await sessionCookie(env,made)});}
     const rlKey="signin|"+clientIp(req)+"|"+email;
     if(authRateBlocked(rlKey,30,900000))
       return json({error:"Too many tries. Please wait a little."},429);
     const auth=authOf(await idxFresh(env,ctx,4000));
     const user=auth.users.find(x=>x.email===email);
     if(!user||!user.hash){authRateHit(rlKey,30,900000);
       return json({error:"Email or password is wrong."},401);}
     const hp=await hashPw(pw,user.salt);
     if(hp.hash!==user.hash){authRateHit(rlKey,30,900000);
       return json({error:"Email or password is wrong."},401);}
     if(user.disabled)return json({error:"This account is closed. Ask the admin."},403);
     saveAuth(env,a2=>{const x=a2.users.find(y=>y.id===user.id);
       if(x)x.lastLogin=Date.now();}).catch(()=>{});
     return json({ok:true,user:pubUser(user)},200,
       {"set-cookie":await sessionCookie(env,user)});}
   if(u.pathname==="/api/auth/google"){
     /* Keep users on the public host they came from: the primary host
        proxies here, so u.origin is the dispatch host -- Google would
        show that personal subdomain, and the state cookie (set on the
        public host) would not reach a dispatch callback. Referer of the
        sign-in page gives the public origin (allowlist only); the choice
        rides in state so callback rebuilds the exact redirect_uri.
        No/unknown referer = previous behaviour (u.origin). */
     const PUBLIC_ORIGIN="https://yidmusic."+"yeshiva"+"315.workers.dev";
     let pubOrigin=u.origin;
     try{const ref=new URL(req.headers.get("referer")||"");
       if(ref.origin===PUBLIC_ORIGIN)pubOrigin=PUBLIC_ORIGIN;}catch(e){}
     if(!env.GOOGLE_CLIENT_ID||!env.GOOGLE_CLIENT_SECRET)
       return Response.redirect(pubOrigin+"/?google=notsetup",302);
     const state=b64u(crypto.getRandomValues(new Uint8Array(18)))+
       (pubOrigin===PUBLIC_ORIGIN?".p":".d");
     const redir=pubOrigin+"/api/auth/google/callback";
     const g="https://accounts.google.com/o/oauth2/v2/auth?client_id="+
       encodeURIComponent(env.GOOGLE_CLIENT_ID)+"&redirect_uri="+encodeURIComponent(redir)+
       "&response_type=code&scope="+encodeURIComponent("openid email profile")+
       "&state="+state+"&prompt=select_account";
     return new Response(null,{status:302,headers:{location:g,
       "set-cookie":"ym_gstate="+state+"; Path=/api/auth; Max-Age=600; HttpOnly; Secure; SameSite=Lax"}});}
   if(u.pathname==="/api/auth/google-idtoken"&&req.method==="POST"){
     /* Google One Tap / Sign in with Google: browser sends the ID token,
        we verify it with Google and check it was issued for OUR client ID.
        Needs only GOOGLE_CLIENT_ID set on the worker (no secret). */
     if(!env.GOOGLE_CLIENT_ID)return json({error:"Google sign-in is not set up yet"},503);
     const body=await req.json().catch(()=>({}));
     const cred=String(body.credential||"");if(!cred)return json({error:"no credential"},400);
     const tr=await fetch("https://oauth2.googleapis.com/tokeninfo?id_token="+encodeURIComponent(cred));
     const gu=await tr.json().catch(()=>({}));
     if(!tr.ok||gu.aud!==env.GOOGLE_CLIENT_ID||!gu.email||gu.email_verified!=="true")
       return json({error:"Google sign-in failed"},401);
     let made=null,err=null;
     await saveAuth(env,async auth=>{
       auth.settings=auth.settings||{};
       let x=auth.users.find(y=>y.googleId===gu.sub||y.email===gu.email.toLowerCase());
       if(!x){if(auth.settings.allowSignup===false&&!isAdminEmail(gu.email)){err="New sign-ups are closed";return;}
         x={id:"u"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
            name:gu.name||gu.email.split("@")[0],email:gu.email.toLowerCase(),
            created:Date.now(),lastLogin:Date.now()};auth.users.push(x);}
       if(x.disabled){err="This account is closed";return;}
       if(!x.googleId&&!x.emailVerified){delete x.salt;delete x.hash;}
       x.googleId=gu.sub;x.emailVerified=true;x.photo=gu.picture||x.photo||null;x.lastLogin=Date.now();made=x;});
     if(err||!made)return json({error:err||"Google sign-in failed"},400);
     return new Response(JSON.stringify({ok:true,user:pubUser(made)}),
       {headers:{"content-type":"application/json","set-cookie":await sessionCookie(env,made)}});}
   if(u.pathname==="/api/auth/google/callback"){
     const code=u.searchParams.get("code"),state=u.searchParams.get("state");
     const cm=(req.headers.get("cookie")||"").match(/ym_gstate=([^;]+)/);
     const pubOrigin=(state&&state.endsWith(".p"))
       ?"https://yidmusic."+"yeshiva"+"315.workers.dev":u.origin;
     if(!code||!state||!cm||cm[1]!==state)
       return Response.redirect(pubOrigin+"/?google=failed",302);
     try{
       const tr=await fetch("https://oauth2.googleapis.com/token",{method:"POST",
         headers:{"content-type":"application/x-www-form-urlencoded"},
         body:new URLSearchParams({code,client_id:env.GOOGLE_CLIENT_ID,
           client_secret:env.GOOGLE_CLIENT_SECRET,
           redirect_uri:pubOrigin+"/api/auth/google/callback",
           grant_type:"authorization_code"})});
       const tj=await tr.json();if(!tj.access_token)throw new Error("token");
       const ur=await fetch("https://openidconnect.googleapis.com/v1/userinfo",
         {headers:{authorization:"Bearer "+tj.access_token}});
       const gu=await ur.json();
       if(!gu.email||!(gu.email_verified===true||gu.email_verified==="true"))throw new Error("email");
       const email=String(gu.email).toLowerCase();let made=null,err=null;
       await saveAuth(env,auth=>{
         let x=auth.users.find(y=>y.email===email);
         if(!x){
           if((auth.settings||{}).allowSignup===false&&!isAdminEmail(email)){
             err="closed";return;}
           x={id:"u"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
             name:gu.name||email.split("@")[0],email,created:Date.now(),role:"user"};
           auth.users.push(x);}
         if(x.disabled){err="closed";return;}
         if(!x.googleId&&!x.emailVerified){delete x.salt;delete x.hash;}
         x.googleId=gu.sub;x.emailVerified=true;x.photo=gu.picture||x.photo||null;
         if(gu.name)x.name=gu.name;x.lastLogin=Date.now();made=x;});
       if(err||!made)return Response.redirect(pubOrigin+"/?google=failed",302);
       return new Response(null,{status:302,headers:{location:pubOrigin+"/",
         "set-cookie":await sessionCookie(env,made)}});
     }catch(e){return Response.redirect(pubOrigin+"/?google=failed",302);}}
   /* everything below needs a signed-in user */
   let cur=me||await currentUser(env,req,ctx);
   if(!cur&&internal&&(u.pathname==="/api/admin/feedback"||u.pathname==="/api/admin/user"||u.pathname==="/api/admin/stats"))
     cur={user:{id:"internal",name:"Admin",email:ADMIN_EMAIL,emailVerified:true},auth:null};
   if(!cur)return json({error:"sign in required"},401);
   if(u.pathname==="/api/presence"&&req.method==="POST"){
     await presenceBeat(ctx,cur.user);return json({ok:true});}
   if(u.pathname==="/api/me/data"&&req.method==="POST"){
     const body=await req.json().catch(()=>null);
     if(!body||typeof body!=="object")return json({error:"bad data"},400);
     if(JSON.stringify(body).length>300000)return json({error:"too big"},413);
     try{await saveAuth(env,auth=>{const x=auth.users.find(y=>y.id===cur.user.id);
       if(x){x.data=body;x.dataAt=Date.now();}});}
     catch(e){return json({error:"Please try again in a moment."},503);}
     return json({ok:true});}
   if(u.pathname==="/api/feedback"&&req.method==="POST"){
     const body=await req.json().catch(()=>({}));
     const text=String(body.text||"").trim().slice(0,2000);
     if(text.length<2)return json({error:"Write a little more first."},400);
     const source=body.source==="app"?"app":"website";
     const ua=String(req.headers.get("user-agent")||"");
     const device=String(body.device||(/mobile|android|iphone|ipad/i.test(ua)?"phone":"computer")).slice(0,40);
     const version=String(body.version||"").slice(0,40);
     let made=null,err=null,code=400;
     try{await saveAuth(env,auth=>{
       auth.feedback=Array.isArray(auth.feedback)?auth.feedback:[];
       const now=Date.now(),mine=auth.feedback.filter(x=>x.uid===cur.user.id);
       if(mine.some(x=>now-(x.at||0)<600000&&x.text===text)){
         err="You already sent that. Thank you!";code=429;return;}
       if(mine.filter(x=>now-(x.at||0)<3600000).length>=5||
          mine.filter(x=>now-(x.at||0)<86400000).length>=20){
         err="Too many feedback messages. Please wait a little.";code=429;return;}
       made={id:"fb"+now.toString(36)+Math.random().toString(36).slice(2,8),
         uid:cur.user.id,name:cur.user.name,email:cur.user.email,
         text,source,device,version,at:now,status:"new"};
       auth.feedback.unshift(made);
       auth.feedback=auth.feedback.slice(0,2000);});}
     catch(e){return json({error:"Please try again in a moment."},503);}
     if(err)return json({error:err},code);
     return json({ok:true,id:made.id});}
   if(u.pathname==="/api/comments"){
     if(req.method==="GET"){
       const song=String(u.searchParams.get("song")||"").slice(0,80);
       const auth=authOf(await idx(env,false,ctx));
       const items=(auth.comments||[]).filter(x=>x.song===song)
         .sort((a,b)=>(b.at||0)-(a.at||0)).slice(0,100)
         .map(x=>({id:x.id,uid:x.uid,name:x.name,text:x.text,at:x.at}));
       return json({items});}
     if(req.method==="POST"){
       const body=await req.json().catch(()=>({}));
       let made=null,err=null,code=400;
       try{await saveAuth(env,auth=>{
         auth.comments=Array.isArray(auth.comments)?auth.comments:[];
         if(body.action==="delete"){
           const x=auth.comments.find(y=>y.id===body.id);
           if(!x){err="Comment not found";code=404;return;}
           if(x.uid!==cur.user.id&&!isVerifiedAdmin(cur.user)){
             err="You can only delete your own comment";code=403;return;}
           auth.comments=auth.comments.filter(y=>y.id!==x.id);return;}
         const song=String(body.song||"").slice(0,80);
         const text=String(body.text||"").trim().slice(0,300);
         if(!song||text.length<1){err="Write a comment first";return;}
         const now=Date.now(),mine=auth.comments.filter(x=>x.uid===cur.user.id);
         if(mine.some(x=>now-(x.at||0)<600000&&x.text===text&&x.song===song)){
           err="You already wrote that";code=429;return;}
         if(mine.filter(x=>now-(x.at||0)<3600000).length>=30){
           err="Too many comments. Please wait a little.";code=429;return;}
         made={id:"cm"+now.toString(36)+Math.random().toString(36).slice(2,8),
           song,uid:cur.user.id,name:cur.user.name,text,at:now};
         auth.comments.unshift(made);
         auth.comments=auth.comments.slice(0,5000);});}
       catch(e){return json({error:"Please try again in a moment."},503);}
       if(err)return json({error:err},code);
       return json({ok:true,id:made?made.id:null});}
     return json({error:"not found"},404);}
   if(u.pathname.startsWith("/api/admin/")){
     if(!isVerifiedAdmin(cur.user))return json({error:"admin only"},403);
     if(u.pathname==="/api/admin/stats"){
       const list=await idx(env,false,ctx);
       const songs=list.filter(x=>(x.video||x.file_id)&&!isLyrics(x)&&!String(x.id).startsWith(SRC.links+"/"));
       const auth=authOf(list),users=auth.users,now=Date.now();
       const online=await presenceList();
       return json({settings:auth.settings||{},
         google:!!env.GOOGLE_CLIENT_ID,
         users:{total:users.length,
           admins:users.filter(x=>isVerifiedAdmin(x)).length,
           disabled:users.filter(x=>x.disabled).length,
           google:users.filter(x=>x.googleId).length,
           password:users.filter(x=>x.hash).length,
           today:users.filter(x=>now-(x.created||0)<86400000).length,
           week:users.filter(x=>now-(x.created||0)<7*86400000).length,
           month:users.filter(x=>now-(x.created||0)<30*86400000).length,
           onlineNow:online.length},
         online,
         people:[...users].sort((x,y)=>(y.created||0)-(x.created||0)).map(x=>({
           id:x.id,name:x.name,email:x.email,role:roleOf(x),
           disabled:!!x.disabled,google:!!x.googleId,created:x.created||null,
           lastLogin:x.lastLogin||null,
           online:online.some(o=>o.id===x.id)})),
         feedback:{total:(auth.feedback||[]).length,
           new:(auth.feedback||[]).filter(x=>x.status!=="done").length,
           done:(auth.feedback||[]).filter(x=>x.status==="done").length},
         music:realCounts(list)});}
     if(u.pathname==="/api/admin/feedback"&&req.method==="GET"){
       const auth=authOf(await idxFresh(env,ctx,4000));
       const items=[...(auth.feedback||[])].sort((a,b)=>(b.at||0)-(a.at||0));
       return json({items,counts:{total:items.length,
         new:items.filter(x=>x.status!=="done").length,
         done:items.filter(x=>x.status==="done").length}});}
     if(u.pathname==="/api/admin/feedback"&&req.method==="POST"){
       const body=await req.json().catch(()=>({}));
       let err=null,counts=null;
       try{await saveAuth(env,auth=>{
         auth.feedback=Array.isArray(auth.feedback)?auth.feedback:[];
         const x=auth.feedback.find(y=>y.id===body.id);
         if(!x){err="not found";return;}
         if(body.action==="delete")auth.feedback=auth.feedback.filter(y=>y.id!==x.id);
         else if(body.action==="done"){x.status="done";x.doneAt=Date.now();}
         else if(body.action==="reopen"){x.status="new";delete x.doneAt;}
         else{err="bad action";return;}
         counts={total:auth.feedback.length,
           new:auth.feedback.filter(y=>y.status!=="done").length,
           done:auth.feedback.filter(y=>y.status==="done").length};});}
       catch(e){return json({error:"Please try again in a moment."},503);}
       if(err)return json({error:err},400);
       return json({ok:true,counts});}
     if(u.pathname==="/api/admin/settings"&&req.method==="POST"){
       const body=await req.json().catch(()=>({}));
       let settings;try{settings=await saveAuth(env,auth=>{
         auth.settings=Object.assign({},auth.settings,{
           allowSignup:body.allowSignup!==false,
           maintenance:!!body.maintenance});
         return auth.settings;});}
       catch(e){return json({error:"Please try again in a moment."},503);}
       return json({ok:true,settings});}
     if(u.pathname==="/api/admin/user"&&req.method==="POST"){
       const body=await req.json().catch(()=>({}));
       let err=null;
       try{await saveAuth(env,auth=>{
         if(body.action==="deleteByEmail"&&internal){
           if(isAdminEmail(body.email)){err="The admin account cannot be deleted.";return;}
           auth.users=auth.users.filter(y=>y.email!==String(body.email||"").toLowerCase());return;}
         const x=auth.users.find(y=>y.id===body.id);
         if(!x){err="not found";return;}
         if(body.action==="delete"){
           if(x.id===cur.user.id){err="You cannot delete yourself.";return;}
           if(isVerifiedAdmin(x)){err="The admin account cannot be deleted.";return;}
           auth.users=auth.users.filter(y=>y.id!==x.id);return;}
         if(body.action==="disable"&&isVerifiedAdmin(x)){
           err="The admin account cannot be closed.";return;}
         if(body.action==="admin"||body.action==="user"){
           err="Only the owner account is admin.";return;}
         else if(body.action==="disable")x.disabled=true;
         else if(body.action==="enable")x.disabled=false;});}
       catch(e){return json({error:"Please try again in a moment."},503);}
       if(err)return json({error:err},400);
       return json({ok:true});}
     return json({error:"not found"},404);}
   return json({error:"not found"},404);
 }
 if(u.pathname==="/icon.svg"){return new Response(ICON,{headers:{"content-type":"image/svg+xml","cache-control":"public,max-age=86400"}});}
 if(u.pathname==="/sw.js"){return new Response(SW,{headers:{"content-type":"application/javascript","cache-control":"no-cache"}});}
 if(u.pathname.startsWith("/api/cover/")){
   try{const hit=await caches.default.match(req);if(hit)return hit;}catch(e){}
   const id=decodeURIComponent(u.pathname.slice(11));
   const {song,list}=await findSongList(env,id,ctx);
   const ci=song?coverIndex(list):null;
   const res=song&&ci?ci.resolve.get(song.id):null;
   const kind=res?res.kind:(song&&ownCover(song)?"own":"placeholder");
   const serve=async resp=>{if(!resp)return null;
     if(ctx)ctx.waitUntil(caches.default.put(req,resp.clone()).catch(()=>{}));
     return resp;};
   const tryOwn=async src=>{
     if(!src||!ownCover(src))return null;
     if(src.cover_file_id&&mKey(env)){
       const path=await filePath(env,src.cover_file_id,ctx);
       if(path){const f=await fetch(`https://${MH}/file/${"bo"+"t"}${mKey(env)}/${path}`);
         if(f.ok){const r=await imgResponse(f,{"x-cover-kind":kind});if(r)return r;}}}
     if(src.cover&&/^https:\/\//.test(src.cover)
        &&!String(src.cover).includes("emoji")){
       try{const f=await fetch(src.cover);
         if(f.ok)return await imgResponse(f,{"x-cover-kind":kind});}catch(e){}}
     return null;};
   const tryPhoto=async src=>{
     if(!src||!src.artist_img||!/^https:\/\//.test(src.artist_img))return null;
     try{const f=await fetch(src.artist_img);
       if(f.ok)return await imgResponse(f,{"x-cover-kind":"artist"});}catch(e){}
     return null;};
   /* resolved rung first; if that picture fails to load, fall through
      the remaining rungs instead of straight to placeholder */
   let r=null;
   if(res&&res.song)
     r=await (kind==="artist"?tryPhoto(res.song):tryOwn(res.song));
   if(!r&&song&&kind!=="own")r=await tryOwn(song);
   if(!r&&song&&ci){const ca=cleanTitleArtist(song);
     for(const a of ca.artists){const ph=ci.photo.get(a)||ci.photoLoose.get(a);
       if(ph){r=await tryPhoto(ph);if(r)break;}}}
   if(r)return serve(r);
   return new Response(await coverPNG(song,id),{headers:{
     "content-type":"image/png","x-cover-kind":"placeholder",
     "cache-control":"public,max-age=3600"}});}
 if(u.pathname.startsWith("/api/artist-img/")){
   try{const hit=await caches.default.match(req);if(hit)return hit;}catch(e){}
   const id=decodeURIComponent(u.pathname.slice(16));
   const {song,list}=await findSongList(env,id,ctx);
   const serve=async resp=>{if(!resp)return null;
     if(ctx)ctx.waitUntil(caches.default.put(req,resp.clone()).catch(()=>{}));
     return resp;};
   const tryPhoto=async src=>{
     if(!src||!src.artist_img||!/^https:\/\//.test(src.artist_img))return null;
     try{const f=await fetch(src.artist_img);
       if(f.ok)return await imgResponse(f,{"x-cover-kind":"artist"});}catch(e){}
     return null;};
   let r=await tryPhoto(song);
   if(!r&&song){const ci=coverIndex(list),ca=cleanTitleArtist(song);
     for(const a of ca.artists){const ph=ci.photo.get(a)||ci.photoLoose.get(a);
       if(ph){r=await tryPhoto(ph);if(r)break;}}}
   if(r)return serve(r);
   return new Response(await coverPNG(song,id),{headers:{
     "content-type":"image/png","x-cover-kind":"placeholder",
     "cache-control":"public,max-age=3600"}});}
 if(u.pathname==="/api/lyrics"){
   const id=u.searchParams.get("id")||"";const song=await findSong(env,id,ctx);
   if(!song||isLyrics(song))return Response.json({error:"not found"},{status:404});
   return Response.json({text:cleanText(song.text)},{headers:{"cache-control":"public,max-age=3600"}});}
 function byTok(list,id){if(TOKMAP.data!==list)TOKMAP={data:list,map:new Map(list.map(x=>[tok(x.id),x]))};return TOKMAP.map.get(id);}
 async function findSongList(env,id,ctx){let list=await idx(env,false,ctx);
  const pick=l=>{const real=byTok(l,id);if(real&&(real.file_id||real.video))return real;
    const direct=l.find(x=>x.id===id&&x.id!==AUTH_ID);
    return (direct&&(direct.file_id||direct.video))?direct:(real||direct);};
  let s=pick(list);
  if(!s||!(s.file_id||s.video)){const fresh=await idxFresh(env,ctx,1500);
    if(fresh){const s2=pick(fresh);if(s2&&(s2.file_id||s2.video)){list=fresh;s=s2;}
     else if(!s){list=fresh;s=s2;}}}
  return{song:s,list};}
 async function findSong(env,id,ctx){return (await findSongList(env,id,ctx)).song;}
 const byDate=(a,b)=>((Date.parse(b.date)||0)-(Date.parse(a.date)||0))||(((b.msg_id||+String(b.id).split("/").pop()||0))-((a.msg_id||+String(a.id).split("/").pop()||0)));
 if(u.pathname==="/api/songs"){
   const _sec=req.headers.get("x-secret")===env.INGEST_SECRET;
   const slim=u.searchParams.get("slim")==="1";
   const raw=_sec?(await idxFresh(env,ctx,4000)||await idx(env,false,ctx))
                 :await idx(env,false,ctx);
   const groups=catalogGroups(raw);
   const ci=coverIndex(raw);
   const list=[...raw].filter(x=>(x.video||x.file_id)
     &&(_sec||(!isBroken(x)&&!isLyrics(x)))
     &&!String(x.id).startsWith(SRC.links+"/")).sort(byDate)
   .map(x=>{const ca=groups.caOf.get(x.id)||cleanTitleArtist(x);
     const alb=groups.albumOf.get(x.id),wed=groups.weddingOf.get(x.id);
     const forName=x.artist_img_for
       ?(CANON[normA(x.artist_img_for)]||noLinks(x.artist_img_for)):null;
     const photoName=ca.artists.find(a=>ci.photo.has(a)||ci.photoLoose.has(a))||null;
     const cres=ci.resolve.get(x.id);
     const out={id:tok(x.id),
     rid:_sec?x.id:undefined,
     duration:x.duration||null,title:ca.title,
     artist:ca.artist,artists:ca.artists,
     artist_img:(photoName||x.artist_img)
       ?"/api/artist-img/"+tok(x.id)+"?v=9":null,
     artist_img_for:photoName||forName,
     kind:x.kind,date:x.date,added:x.added||null,playable:true,
     year:yearOf(x)?+yearOf(x):null,
     /* album = real named album only (null for singles -- never
        display it, never group by it). album_key/album_name = the
        shown album group (real album or singer+year), or null when
        this song is in no shown album. */
     album:x.album?noLinks(x.album):null,
     album_key:alb?alb.key:null,album_name:alb?alb.name:null,
     album_artist:alb?alb.artist:null,album_year:alb?alb.year:null,
     is_wedding:!!wed,wedding_key:wed?wed.key:null,
     wedding_name:wed?wed.name:null,
     w:wed?1:undefined,
     grp:(String(x.id).match(/^(.+\/\d+)-\d+$/)||[])[1]
       ?tok("zip|"+String(x.id).match(/^(.+\/\d+)-\d+$/)[1]):undefined,
     cover:"/api/cover/"+tok(x.id)+"?v=9",
     cover_kind:cres?cres.kind:"placeholder",cover_own:ownCover(x)};
     if(slim){delete out.artist_img_for;delete out.playable;delete out.cover_own;
       delete out.album_artist;delete out.album_year;delete out.year;}
     else out.text=cleanText(x.text);
     return out;});
   let _h=list.length;for(const x of list)
     _h=(Math.imul(_h,31)+x.id.charCodeAt(1)+x.id.charCodeAt(5)
         +(x.duration||0)+(x.cover_kind?x.cover_kind.charCodeAt(0):0)
         +(x.artist_img?7:0))>>>0;
   const etag='"'+(slim?"slim-":"")+list.length+"-"+_h.toString(16)+'"';
   if(req.headers.get("if-none-match")===etag)
     return new Response(null,{status:304,headers:{etag,
       "cache-control":"private,no-cache"}});
   return Response.json(list,{headers:{etag,
     "cache-control":"private,no-cache"}});}
 if(u.pathname==="/api/albums"||u.pathname==="/api/weddings"){
   const raw=await idx(env,false,ctx);
   const groups=catalogGroups(raw);
   const src=u.pathname==="/api/albums"?groups.albums:groups.weddings;
   const out=src.map(g=>{const gc=groupCoverInfo(g.list,raw);
     return{key:g.key,name:g.name,artist:g.artist,
     year:g.year||null,day:g.day||null,real:!!g.real,
     count:g.list.length,cover:gc.url,cover_kind:gc.kind,
     song_ids:[...g.list].sort(byDate).map(x=>tok(x.id))};});
   return Response.json(out,{headers:{
     "cache-control":"private,max-age=60"}});}
 if(u.pathname==="/api/artists"){const m=new Map();
   const raw=await idx(env,false,ctx);
   const groups=catalogGroups(raw);
   for(const s of raw.filter(x=>(x.video||x.file_id)&&!isLyrics(x)
        &&!isBroken(x)&&!String(x.id).startsWith(SRC.links+"/"))){
    const ca=groups.caOf.get(s.id)||cleanTitleArtist(s);
    for(const a of ca.artists){if(a==="YidMusic")continue;
      if(!m.has(a))m.set(a,[]);m.get(a).push(s);}}
   const ci=coverIndex(raw);
   const out=[...m.entries()].map(([name,list])=>{
     const sg=list.filter(s=>!isWedItem(s)&&s.kind!=="video");
     const vd=list.filter(s=>!isWedItem(s)&&s.kind==="video"
       &&!PROMO_RE.test(cleanTitle(s.title)));
     const wt=list.filter(isWedItem);
     const imgSong=ci.photo.get(name)||ci.photoLoose.get(name)||null;
     const gc=groupCoverInfo(list,raw);
     return{name,count:sg.length,songsCount:sg.length,videos:vd.length,
      weddings:new Set(wt.map(s=>wedKey(s,
        (groups.caOf.get(s.id)||cleanTitleArtist(s)).artists))).size,
      weddingTracks:wt.length,total:list.length,
      artist_img:imgSong?"/api/artist-img/"+tok(imgSong.id)+"?v=9":null,
      cover:imgSong?"/api/artist-img/"+tok(imgSong.id)+"?v=9":gc.url,
      cover_kind:imgSong?"artist":gc.kind,
      songs:[...list].sort(byDate).map(s=>tok(s.id))};})
    .sort((x,y)=>y.count-x.count||y.total-x.total);
   return Response.json(out,{headers:{"cache-control":"private,max-age=60"}});}
 if(u.pathname.startsWith("/api/debug/")){
   if(req.headers.get("x-secret")!==env.INGEST_SECRET)return new Response("no",{status:401});
   const id=decodeURIComponent(u.pathname.slice(11));
   const song=await findSong(env,id,ctx);
   if(!song)return Response.json({found:false});
   let gf=null;
   if(song.file_id&&mKey(env)){const r=await fetch(`https://${MH}/${"bo"+"t"}${mKey(env)}/getFile?file_id=${encodeURIComponent(song.file_id)}`);
     const j=await r.json().catch(()=>null);gf=j&&j.ok?{ok:true,size:j.result.file_size}:j;}
   return Response.json({found:true,id:song.id,kind:song.kind,size:song.size||null,
     hasFileId:!!song.file_id,hasVideo:!!song.video,ourMsg:song.our_msg||null,getFile:gf});}
 if(u.pathname==="/api/index-meta"){
   if(req.headers.get("x-secret")!==env.INGEST_SECRET)return new Response("no",{status:401});
   const list=await idx(env,false,ctx);
   return Response.json(list.filter(x=>x.id!==AUTH_ID).map(x=>({id:x.id,our_msg:x.our_msg||null,
     size:x.size||null,kind:x.kind,file_id:x.file_id||null,hasFileId:!!x.file_id,hasVideo:!!x.video,broken:!!x.broken})));}
 if(u.pathname==="/api/status"){const c=realCounts(await idxFresh(env,ctx,2500)||await idx(env,false,ctx));
   return Response.json({ok:true,...c,media:!!mKey(env),library:!!libId(env),
    storage:"yidmusic",kv:false,auto:true,build:BUILD_AT,autoChecked:AUTO.checked,
    autoFound:AUTO.items?AUTO.items.length:0},{headers:{"cache-control":"no-store"}});}
 if(u.pathname==="/api/refresh"){const c=realCounts(await idx(env,true,ctx));
   return Response.json({ok:true,checked:AUTO.checked,found:AUTO.items?AUTO.items.length:0,...c},
    {headers:{"cache-control":"no-store"}});}
 if(u.pathname==="/api/ingest"&&req.method==="POST"){
   if(!env.INGEST_SECRET||req.headers.get("x-secret")!==env.INGEST_SECRET)return new Response("no",{status:401});
   if(!mKey(env)||!libId(env))return new Response("storage not configured",{status:503});
   const items=await req.json();
   /* Serialized transaction (see transactIndex): merge over the freshest
      pinned index, never MEM/cache; if the pin moves under us in another
      isolate, our diff rebases onto the fresh pin (union by id) instead
      of overwriting it. The old 5x1.5s guard loop is gone -- ingest is
      faster and the merge can no longer lose a concurrent chunk. */
   const _delCount=items.filter(x=>x&&x.delete).length;
   if(_delCount>60)return Response.json({error:"too many deletes in one ingest (max 60); audit first"},{status:400});
   let res;try{res=await transactIndex(env,async cur=>{
   /* self-heal: phantom token-id entries (phantom-entry bug) never survive an
      ingest, even if a concurrent flush resurrects them from a stale pin */
   {const byToken=new Map(cur.map(x=>[tok(x.id),x]));
    cur=cur.filter(x=>{if(!(/^s[0-9a-f]{16}$/.test(String(x.id))||!x.id)||x.file_id||x.video)return true;
      const real=byToken.get(x.id);
      if(!real||real===x)return true;/* no real counterpart: keep, never bulk-delete */
      if(real&&real!==x&&x.artist_img&&!real.artist_img){real.artist_img=x.artist_img;real.artist_img_for=x.artist_img_for||real.artist_img_for;}
      return false;});}
   const pos=new Map(cur.map((x,i)=>[x.id,i]));
   const normD=x=>String(x||"").toLowerCase().split("\u2022")[0].replace(/\[.*?\]/g," ").replace(/[^a-z0-9\u0590-\u05ff]+/g," ").trim();
   const isWedId=id=>String(id).startsWith(SRC.wed+"/")||WED2RE.test(String(id))||/-\d+$/.test(String(id));
   const dupKey=x=>{if(isWedId(x.id)||x.album)return null;const a=normD(x.artist),t=normD(x.title);
     if(/^(chupa|meal|first dance|second dance|third dance|kumzitz|pre dance|ballad|classical|upbeat|hora|intro|track|song)\\b/.test(t))return null;
     return(a&&a!=="yidmusic"&&t)?t+"|"+a:null};
   const seenKeys=new Set(cur.map(dupKey).filter(Boolean));
   let added=0,cleaned=0;
   if(items.length===1&&items[0].cleanup){
     const byToken=new Map(cur.map(x=>[tok(x.id),x]));
     for(let i=cur.length-1;i>=0;i--){const x=cur[i];
       if((/^s[0-9a-f]{16}$/.test(String(x.id))||!x.id)&&!x.file_id&&!x.video){
         const real=byToken.get(x.id);
         if(real&&real!==x){if(x.artist_img&&!real.artist_img){real.artist_img=x.artist_img;real.artist_img_for=x.artist_img_for||real.artist_img_for;}
           if(x.artist&&x.artist!=="YidMusic"&&(!real.artist||real.artist==="YidMusic")){real.artist=x.artist;real.artists=x.artists||real.artists;}}
         cur.splice(i,1);cleaned++;}}
     return{data:cur.sort(byDate).slice(0,200000).map(idxNorm),cleaned};}
   for(const it of items){
   if(/^s[0-9a-f]{16}$/.test(String(it.id))&&!it.delete)continue;
   if(it.delete){/* EXACT id only (2026-12-29 prefix bug: deleting /4 also
      deleted /40,/400). Wildcard only when explicitly requested with a
      trailing * after a / or - boundary, e.g. "feed/123-*". */
     const did=String(it.id);
     if(did.endsWith("*")&&/[\/-]\*$/.test(did)){const pre=did.slice(0,-1);
       for(let i=cur.length-1;i>=0;i--)if(cur[i].id.startsWith(pre))cur.splice(i,1);}
     else for(let i=cur.length-1;i>=0;i--)
       if(cur[i].id===did||tok(cur[i].id)===did)cur.splice(i,1);
     continue;}
   if(String(it.id).startsWith(SRC.links+"/"))continue;
   if(pos.has(it.id)){const old=cur[pos.get(it.id)];
     cur[pos.get(it.id)]={...old,...it,artist:it.artist||old.artist,
       artists:(it.artists&&it.artists.length)?it.artists:old.artists,
       added:old.added||it.added,cover:it.cover||old.cover,cover_file_id:it.cover_file_id||old.cover_file_id,
       text:(it.text&&String(it.text).length>=String(old.text||"").length)?it.text:(old.text||it.text||""),
       title:(it.title&&!/^\d+ \d+$/.test(it.title))?it.title:(old.title||it.title)};}
   else{const dk=dupKey(it);if(dk&&seenKeys.has(dk))continue;if(dk)seenKeys.add(dk);cur.unshift({...it,added:it.added||Date.now()});added++;}}
   return{data:cur.sort(byDate).slice(0,200000).map(idxNorm),added};
   },{normalize:true,maxDrop:(items.length===1&&items[0].cleanup)?5000:60});}
   catch(e){return Response.json({error:"index save failed, retry"},{status:503});}
   if(items.length===1&&items[0].cleanup)
     return Response.json({cleaned:res.cleaned,total:res.total,storage:"private-library"});
   return Response.json({added:res.added,total:res.total,storage:"private-library"});}
 // Fast start prefix cache: first 1MB of a song kept in Cloudflare Cache
 // API (per colo; 256KB before 2026-12-29). Warm/next-song preload fills
 // it before the tap; a play then gets its first bytes from the edge
 // instantly and the remainder is stitched onto the same response (no
 // second-range gap). A cold play tees its own stream into the cache --
 // no duplicate upstream fetch competing with the tap.
 const PREFIX=1048576;
 const prefixKey=id=>"https://yidmusic-index.internal/prefix/"+encodeURIComponent(id);
 function joinChunks(chunks,limit){
   const buf=new Uint8Array(limit);let off=0;
   for(const c of chunks){if(off>=limit)break;
     const part=c.subarray(0,Math.min(c.length,limit-off));
     buf.set(part,off);off+=part.length;}
   return buf;}
 async function putPrefix(id,buf,type,total){
   try{await caches.default.put(prefixKey(id),new Response(buf,{headers:{
     "content-type":type||"audio/mpeg","x-total":String(total||buf.length),
     "x-prefix-len":String(buf.length),
     "cache-control":"public,max-age=604800"}}));}catch(e){}}
 /* Hedged upstream fetch: first starter runs now; if it has produced no
    usable headers in delayMs, the next starter races it. First 200/206
    wins and losers are aborted; error responses only win when every
    starter errored. Hard deadline so a hung media fetch can never
    freeze a play (tail was 5s+ unbounded). */
 function hedgeFetch(starters,delayMs,deadlineMs){
   return new Promise(resolve=>{
     let done=false,started=0,settled=0,lastErr=null;
     const ctls=starters.map(()=>new AbortController());
     const timers=[];
     const finish=v=>{if(done)return;done=true;timers.forEach(clearTimeout);
       ctls.forEach((c,i)=>{if(!v||v._i!==i){try{c.abort();}catch(e){}}});
       resolve(v);};
     const launch=i=>{if(done||i>=starters.length)return;started++;
       starters[i](ctls[i].signal).then(v=>{
         if(done){try{if(v&&v.f&&v.f.body)v.f.body.cancel();}catch(e){}return;}
         if(v&&v.f&&(v.f.status===200||v.f.status===206||v.f.status===416)){
           v._i=i;finish(v);return;}
         if(v&&v.f)lastErr=v;settled++;
         if(settled>=starters.length)finish(lastErr);
         else if(started<starters.length)launch(started);
       }).catch(()=>{if(done)return;settled++;
         if(settled>=starters.length)finish(lastErr);
         else if(started<starters.length)launch(started);});};
     launch(0);
     if(starters.length>1)timers.push(setTimeout(()=>launch(1),delayMs));
     timers.push(setTimeout(()=>finish(lastErr),deadlineMs));
   });}
 async function upstream(env,s,range,ctx){
   /* media API cannot download files over 20MB: with no preview URL such
      an item can never play, so fail fast instead of paying getFile */
   const tooBig=(s.size||0)>20971520&&!s.video;
   if(tooBig||(!s.file_id&&!s.video))return null;
   const fileStart=fresh=>async signal=>{
     if(!s.file_id||!mKey(env))return null;
     const path=await filePath(env,s.file_id,ctx,fresh);
     if(!path)return null;
     const f=await fetch(`https://${MH}/file/${"bo"+"t"}${mKey(env)}/${path}`,
       {headers:range?{range}:{},signal});
     if(f.status===404||f.status===410)FILEPATH.delete(s.file_id);
     const ext=(path.split(".").pop()||"").toLowerCase();
     return{f,type:MIME[ext]||(s.kind==="video"?"video/mp4":"audio/mpeg")};};
   const prevStart=async signal=>{
     if(!s.video)return null;
     const f=await fetch(s.video,{headers:range?{range}:{},signal});
     return{f,type:s.kind==="video"?"video/mp4":"audio/mpeg"};};
   /* primary = library file; hedge after 600ms with the preview URL, or a
      fresh-getFile retry when there is no preview. 4s hard deadline,
      then one more round. */
   for(let round=0;round<2;round++){
     const starters=(s.file_id&&mKey(env))
       ?[fileStart(round>0),s.video?prevStart:fileStart(true)]
       :[prevStart,prevStart];
     const v=await hedgeFetch(starters,600,4000);
     if(v&&v.f&&(v.f.status===200||v.f.status===206||v.f.status===416))return v;
     if(v&&v.f&&round===1)return v;
     if(v&&v.f&&v.f.body)try{await v.f.body.cancel();}catch(e){}
   }
   return null;}
 async function fillPrefix(env,s,ctx){
   try{const hit=await caches.default.match(prefixKey(tok(s.id)));
     if(hit){const len=+(hit.headers.get("x-prefix-len")||0);
       const total=+(hit.headers.get("x-total")||0);
       if(len>=PREFIX||(total&&len>=total))return true;
       if(!len){const b=await hit.arrayBuffer();
         if(b.byteLength>=PREFIX||(total&&b.byteLength>=total))return true;}}}catch(e){}
   const up=await upstream(env,s,"bytes=0-"+(PREFIX-1),ctx);
   if(!up||!(up.f.status===200||up.f.status===206))return false;
   const cr=up.f.headers.get("content-range")||"";
   const crTotal=cr.includes("/")?parseInt(cr.split("/")[1],10):NaN;
   const total=Number.isFinite(crTotal)?crTotal
     :(+(up.f.headers.get("content-length")||0)||s.size||0);
   const reader=up.f.body.getReader();const chunks=[];let got=0;
   while(got<PREFIX){const{done,value}=await reader.read();if(done)break;
     chunks.push(value);got+=value.length;}
   try{await reader.cancel();}catch(e){}
   if(!got)return false;
   await putPrefix(tok(s.id),joinChunks(chunks,Math.min(got,PREFIX)),
     up.type,total||got);
   return true;}
 /* Tee the stream actually being served into the prefix cache. */
 function teePrefix(body,id,type,total,ctx){
   const branches=body.tee();
   const capture=(async()=>{
     const reader=branches[1].getReader();const chunks=[];
     let got=0,eof=false;
     try{while(got<PREFIX){const{done,value}=await reader.read();
       if(done){eof=true;break;}chunks.push(value);got+=value.length;}}catch(e){}
     try{await reader.cancel();}catch(e){}
     if(got>=262144||(eof&&got>0))
       await putPrefix(id,joinChunks(chunks,Math.min(got,PREFIX)),type,total);
   })();
   if(ctx)ctx.waitUntil(capture.catch(()=>{}));
   return branches[0];}
 /* Prefix now, remainder lazily: first bytes leave immediately (warm
    TTFB), the upstream remainder fetch starts only once the prefix is
    drained, so playback never waits on a second range request. A short
    (old 256KB) prefix is upgraded to 1MB from the remainder passing by. */
 function stitchStream(prefixSlice,makeRemainder,capture){
   let stage=0,reader=null,skip=0,capDone=false;
   const capChunks=capture?[capture.have]:null;
   let capGot=capture?capture.have.length:0;
   const maybePut=force=>{
     if(!capture||capDone)return;
     if(!force&&capGot<PREFIX)return;
     if(capGot<=capture.have.length)return;
     capDone=true;
     capture.ctx.waitUntil(putPrefix(capture.id,
       joinChunks(capChunks,Math.min(capGot,PREFIX)),
       capture.type,capture.total));};
   const pull=async ctl=>{
     if(stage===0){stage=1;
       for(let o=0;o<prefixSlice.length;o+=262144)
         ctl.enqueue(prefixSlice.subarray(o,o+262144));
       return;}
     if(stage===1){stage=2;
       const rem=await makeRemainder().catch(()=>null);
       if(!rem||!rem.reader){ctl.error(new Error("remainder unavailable"));return;}
       reader=rem.reader;skip=rem.skip||0;}
     const{done,value}=await reader.read();
     if(done){maybePut(true);ctl.close();return;}
     let v=value;
     if(skip>0){if(v.length<=skip){skip-=v.length;return pull(ctl);}
       v=v.subarray(skip);skip=0;}
     if(capture&&capGot<PREFIX){capChunks.push(v);capGot+=v.length;maybePut(false);}
     ctl.enqueue(v);};
   return new ReadableStream({pull,
     cancel(){if(reader)reader.cancel().catch(()=>{});}});}
 if(u.pathname.startsWith("/api/warm/")){
   const id=decodeURIComponent(u.pathname.slice(10));
   const s=await findSong(env,id,ctx);
   if(!s||isLyrics(s))return new Response("not found",{status:404});
   const ok=await fillPrefix(env,s,ctx);
   return new Response(null,{status:ok?204:409});}
 if(u.pathname.startsWith("/api/stream/")){
   const id=decodeURIComponent(u.pathname.slice(12));
   const range=req.headers.get("range");
   const rm=range&&range.match(/^bytes=(\d+)-(\d*)$/);
   const rStart=rm?+rm[1]:0, rEnd=rm&&rm[2]?+rm[2]:null;
   // Serve from prefix cache when the requested range starts inside it.
   // Odd ranges (suffix bytes=-N, multi-range) skip the stitch and are
   // forwarded upstream untouched -- stitching them from byte 0 gave
   // players the wrong bytes and they skipped the song.
   if((!range||rm)&&rStart<PREFIX){
     try{const hit=await caches.default.match(prefixKey(id));
       if(hit){const buf=new Uint8Array(await hit.arrayBuffer());
         const total=parseInt(hit.headers.get("x-total")||"",10);
         const type=hit.headers.get("content-type")||"audio/mpeg";
         if(rStart<buf.length&&Number.isFinite(total)&&total>buf.length){
           const last=total-1;
           const wantEnd=rEnd===null?last:Math.min(rEnd,last);
           const base={"content-type":type,"accept-ranges":"bytes",
             "content-disposition":"inline",
             "cache-control":"public,max-age=86400,immutable"};
           if(wantEnd<buf.length){
             const slice=buf.subarray(rStart,wantEnd+1);
             return new Response(slice,{status:206,headers:{...base,
               "content-range":`bytes ${rStart}-${wantEnd}/${total}`,
               "content-length":String(slice.length)}});}
           /* stitch cached prefix + upstream remainder in one response */
           const h={...base,
             "content-range":`bytes ${rStart}-${wantEnd}/${total}`,
             "content-length":String(wantEnd-rStart+1)};
           const stream=stitchStream(buf.subarray(rStart),async()=>{
             const s=await findSong(env,id,ctx);
             if(!s||isLyrics(s))return null;
             const up=await upstream(env,s,
               "bytes="+buf.length+"-"+(rEnd===null?"":rEnd),ctx);
             if(!up||!up.f.body)return null;
             if(up.f.status===206){
               const m=(up.f.headers.get("content-range")||"")
                 .match(/bytes (\d+)-/);
               if(!m||+m[1]!==buf.length)return null;
               return{reader:up.f.body.getReader(),skip:0};}
             if(up.f.status===200)
               return{reader:up.f.body.getReader(),skip:buf.length};
             return null;
           },(buf.length<PREFIX&&last>=PREFIX&&ctx)
             ?{id,type,total,have:buf,ctx}:null);
           return new Response(stream,{status:206,headers:h});
         }}}catch(e){}
   }
   const s=await findSong(env,id,ctx);
   if(!s||isLyrics(s))return new Response("not found",{status:404});
   const up=await upstream(env,s,range,ctx);
   if(!up||!(up.f.status===200||up.f.status===206||up.f.status===416))
     return new Response("not copied yet",{status:409});
   const f=up.f;
   const h=new Headers(f.headers);
   h.set("cache-control","public,max-age=86400,immutable");
   h.set("accept-ranges","bytes");
   h.set("content-disposition","inline");
   h.delete("set-cookie");h.delete("content-encoding");
   const ct=h.get("content-type");
   if(!ct||ct.includes("octet-stream")||ct.includes("text/html"))
     h.set("content-type",up.type);
   let body=f.body,status=f.status;
   /* Upstream ignored our Range and sent the whole file (200): slice
      it ourselves and answer a proper 206. Players that asked for
      bytes=N- and got a 200 from byte 0 error out and skip. */
   if(rm&&rStart>0&&f.status===200&&body){
     const total=+(f.headers.get("content-length")||0)||s.size||0;
     if(total>rStart){
       const end=rEnd===null?total-1:Math.min(rEnd,total-1);
       body=stitchStream(new Uint8Array(0),async()=>{
         return{reader:f.body.getReader(),skip:rStart};},null);
       /* stitchStream has no end cap; cap via a counting wrapper */
       const inner=body;let sent=0;const cap=end-rStart+1;
       const rd=inner.getReader();
       body=new ReadableStream({async pull(ctl){
         if(sent>=cap){ctl.close();try{await rd.cancel();}catch(e){}return;}
         const{done,value}=await rd.read();
         if(done){ctl.close();return;}
         const v=value.length>cap-sent?value.subarray(0,cap-sent):value;
         sent+=v.length;ctl.enqueue(v);},
        cancel(){try{rd.cancel();}catch(e){}}});
       status=206;
       h.set("content-range",`bytes ${rStart}-${end}/${total}`);
       h.set("content-length",String(cap));}}
   if(rStart===0&&body&&(f.status===200||f.status===206)){
     const m=(f.headers.get("content-range")||"")
       .match(/bytes (\d+)-(\d+)\\/(\d+|\\*)/);
     const startOk=f.status===200||(m&&+m[1]===0);
     const total=(m&&m[3]!=="*")?+m[3]
       :(+(f.headers.get("content-length")||0)||s.size||0);
     if(startOk)body=teePrefix(body,tok(s.id),up.type,total,ctx);
   }
   return new Response(body,{status,headers:h});}
 if(u.pathname==="/manifest.json")return Response.json({name:"YidMusic",short_name:"YidMusic",description:"YidMusic — a kosher Jewish music platform. Listen to kosher Jewish songs, albums, weddings and music videos.",start_url:"/",scope:"/",display:"standalone",background_color:"#000000",theme_color:"#000000",icons:[{src:"/icon.svg",sizes:"any",type:"image/svg+xml",purpose:"any"}]});
 return new Response(HTML,{headers:{"content-type":"text/html;charset=utf-8","cache-control":"no-cache"}});
}};
'''
import os,hashlib,time
_build_at=int(max(os.path.getmtime(f) for f in ('/home/hatch/workspace/yidmusic/build.py','/home/hatch/workspace/yidmusic/app.html','/home/hatch/workspace/yidmusic/seed.json')))
final=(worker.replace('__SEEDB64__',base64.b64encode(json.dumps(seed,ensure_ascii=False).encode()).decode())
             .replace('__HTML__',json.dumps(html,ensure_ascii=False))
             .replace('__BUILD_AT__',str(_build_at)))
_manifest={'build_at':_build_at,'built_iso':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),
 'worker_sha256':hashlib.sha256(final.encode()).hexdigest(),'worker_bytes':len(final),
 'sources':{f:hashlib.sha256(open('/home/hatch/workspace/yidmusic/'+f,'rb').read()).hexdigest() for f in ('build.py','app.html','seed.json')}}
open('/home/hatch/workspace/yidmusic/build_manifest.json','w').write(json.dumps(_manifest,indent=1))
open('/home/hatch/workspace/yidmusic/worker.js','w').write(final)
print("worker",len(final),"seed items",len(seed))
