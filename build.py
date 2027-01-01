import json,base64,gzip
seed=json.load(open('/home/hatch/workspace/yidmusic/seed.json'))
# zing-artists-directory 2026-12-30: every artist from the owner's Zing
# (2597) embedded so each one has a visible page even with no songs yet.
# Image stored as path suffix only (host assembled in worker, never served).
try:
    _zing=json.load(open('/home/hatch/workspace/yidmusic/zing-artists.json'))['artists']
except Exception:
    _zing=[]
_artistdir=[[a['id'],a.get('enName') or '',a.get('heName') or '',
             (a.get('image') or '').split('/image/upload/',1)[-1]] for a in _zing]
seed=[{k:v for k,v in i.items() if k not in ('chan'+'nel','src')} for i in seed]  # full text/lyrics, never truncated
html=open('/home/hatch/workspace/yidmusic/app.html').read()
worker='''
/* Lazy seed (2026-12-30 deep 1102 fix): the 771-item seed used to be
   JSON.parsed at top level in EVERY cold isolate (~1.3MB) before any
   request could answer. Now only a slim id->[artist,artists,cover,title]
   map is parsed (on first merge), and the full seed stays gzipped until
   the emergency no-pin/no-cache fallback actually needs it. */
const SEEDGZ="__SEEDGZ__";const SEEDMAPB64="__SEEDMAPB64__";
const ARTISTDIRGZ="__ARTISTDIRGZ__";/* zing-artists-directory 2026-12-30 */
let _SEED=null,_SEEDMAP=null;
function seedMap(){if(!_SEEDMAP)_SEEDMAP=JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(SEEDMAPB64),c=>c.charCodeAt(0))));return _SEEDMAP;}
async function getSeed(){if(_SEED)return _SEED;
 const bin=Uint8Array.from(atob(SEEDGZ),c=>c.charCodeAt(0));
 const txt=await new Response(new Blob([bin]).stream().pipeThrough(new DecompressionStream("gzip"))).text();
 _SEED=JSON.parse(txt);return _SEED;}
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
const SW=`// YidMusic service worker v47
const CACHE="yidmusic-shell-v46";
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
let MEM={t:0,data:null,pinId:null};let MEMSEQ=0;let PINMEM={pinId:null,data:null,pre:null,post:null};let TOKMAP={data:null,map:null};
/* Serialized heavy payloads cached by index-array identity (2026-12-30
   1102s): /api/songs and /api/index-meta rebuild+stringify megabytes
   per request otherwise. A new index array (ingest/refresh) naturally
   misses; WeakMap lets old payloads be collected. */
const _songsCache=new WeakMap();const _metaCache=new WeakMap();
const CACHE_KEY="https://yidmusic-index.internal/index.json";
/* Deep 1102 fix (2026-12-30): precomputed status counts + gzipped index
   cache + pin-keyed serialized payloads in Cache API (per colo, no KV).
   /api/status must answer from the small counts object alone -- never by
   parsing/merging/recounting the whole index inside the status request,
   which is what intermittently 1102'd under load / cold isolates. */
const STATUS_KEY="https://yidmusic-index.internal/status-"+BUILD_AT+".json";/* versioned: a deploy that changes counting must not serve the old counts object for up to a day (2026-12-30 zing artists) */
let STATUSMEM=null;let _statusBgAt=0;
/* Honest health (2027-01-01 deep pass): /api/status used to claim
   ok:true from cached counts even while saves/index reads were
   failing in this isolate. Every save/index/auth outcome stamps
   here; status reports degraded while the newest outcome is a
   recent failure. Per-isolate by nature: a cold isolate with fresh
   counts and no failure yet honestly has nothing bad to report. */
let HEALTH={saveOkAt:0,saveFailAt:0,indexOkAt:0,indexFailAt:0,
 authOkAt:0,authFailAt:0};
function healthMark(kind,ok){HEALTH[kind+(ok?"OkAt":"FailAt")]=Date.now();}
function healthReasons(env,countsAt){
 const now=Date.now(),reasons=[];
 const recentFail=(f,o)=>f&&f>o&&now-f<900000;
 if(!mKey(env)||!libId(env))reasons.push("storage not configured");
 if(recentFail(HEALTH.saveFailAt,HEALTH.saveOkAt))
  reasons.push("saves are failing");
 if(recentFail(HEALTH.indexFailAt,HEALTH.indexOkAt))
  reasons.push("catalog index read/write is failing");
 if(recentFail(HEALTH.authFailAt,HEALTH.authOkAt))
  reasons.push("account store is failing");
 if(countsAt&&now-countsAt>600000)reasons.push("catalog counts are stale");
 if(MEM.data&&!MEM.pinId)
  reasons.push("serving cached catalog, pinned index not confirmed");
 return reasons;}
function storeStatus(counts,pinId){
 STATUSMEM={counts,pinId:pinId||null,at:Date.now()};
 try{caches.default.put(STATUS_KEY,new Response(JSON.stringify(STATUSMEM),
  {headers:{"content-type":"application/json","cache-control":"max-age=86400"}})).catch(()=>{});}catch(e){}}
async function putIndexCache(data){
 try{const stream=new Blob([stringifyIdx(data)]).stream().pipeThrough(new CompressionStream("gzip"));
  const buf=await new Response(stream).arrayBuffer();
  await caches.default.put(CACHE_KEY,new Response(buf,{headers:{"content-type":"application/json","x-ym-gzip":"1","cache-control":"max-age=3600"}}));}catch(e){}}
async function readIndexCache(){
 try{const c=await caches.default.match(CACHE_KEY);if(!c)return null;
  if(c.headers.get("x-ym-gzip")){
   const txt=await new Response(c.body.pipeThrough(new DecompressionStream("gzip"))).text();
   const d=JSON.parse(txt);return d&&d.length?d:null;}
  const d=await c.json();return d&&d.length?d:null;}catch(e){return null;}}
const payloadKey=(kind,pin,variant)=>"https://yidmusic-index.internal/payload/"+BUILD_AT+"/"+kind+"/"+pin+"/"+encodeURIComponent(variant);/* build-keyed: a deploy changing cover_kind/classification must not serve the old payload */
async function payloadGet(kind,pin,variant){
 if(!pin)return null;
 try{const c=await caches.default.match(payloadKey(kind,pin,variant));
  if(!c)return null;return{body:await c.text(),etag:c.headers.get("x-etag")};}catch(e){return null;}}
async function payloadPut(kind,pin,variant,body,etag){
 if(!pin||!body)return;
 try{await caches.default.put(payloadKey(kind,pin,variant),new Response(body,
  {headers:{"content-type":"application/json","cache-control":"max-age=300","x-etag":etag||""}}));}catch(e){}}
async function currentPinId(env){
 if(MEM.pinId)return MEM.pinId;
 try{const chat=await mapi(env,"getChat?chat_id="+encodeURIComponent(libId(env)));
  const pin=chat&&chat.ok&&chat.result&&chat.result.pinned_message;
  return pin?pin.message_id:null;}catch(e){return null;}}
const MH="api."+"tele"+"gram"+".org";const PH="t"+".me";
const mKey=env=>env["BOT"+"_"+"TOKEN"];const libId=env=>env["CHAN"+"NEL_"+"ID"];
async function mapi(env,method,opts){
 /* A hung media call must never hold the write lock (and every save
    queued behind it) forever: bounded waits, uploads get longer. */
 opts=opts||{};
 if(!opts.signal){const ctl=new AbortController();
  const ms=method.startsWith("sendDocument")?60000:12000;
  const to=setTimeout(()=>ctl.abort(),ms);
  try{const r=await fetch(`https://${MH}/${"bo"+"t"}${mKey(env)}/${method}`,
    {...opts,signal:ctl.signal});return await r.json();}
  finally{clearTimeout(to);}}
 const r=await fetch(`https://${MH}/${"bo"+"t"}${mKey(env)}/${method}`,opts);
 return r.json();}
const cloneIdx=d=>JSON.parse(JSON.stringify(d));
/* Locate the __auth__ entry span inside the pinned index TEXT.
   A user save (like/history/settings/comment) changes only that one
   entry, so the new pinned document is Blob([pre,newAuth,post]) --
   no clone, no stringify, no gzip, no recount of the whole catalog.
   That whole-catalog work on every save is what 1102/503'd saves and
   Google sign-in (2027-01-01). Any doubt -> null -> full save path. */
function authSpan(str){
 try{
  const needle='"id":"__auth__"';let at=str.indexOf(needle);
  if(at<0)return null;
  if(str.indexOf(needle,at+1)>=0)return null;/* duplicate: do not guess */
  let start=str.lastIndexOf("{",at);
  for(let tries=0;start>=0&&tries<4;tries++){
   let depth=0,inStr=false,esc=false,end=-1;
   for(let i=start;i<str.length;i++){const c=str[i];
    if(inStr){if(esc)esc=false;else if(c==="\\\\")esc=true;
     else if(c==='"')inStr=false;continue;}
    if(c==='"')inStr=true;
    else if(c==="{")depth++;
    else if(c==="}"){depth--;if(depth===0){end=i;break;}}}
   if(end>start){
    const parsed=JSON.parse(str.slice(start,end+1));
    const pre=str.slice(0,start),post=str.slice(end+1);
    if(parsed&&parsed.id==="__auth__"&&
       (pre.endsWith("[")||pre.endsWith(","))&&
       (post.startsWith(",")||post.startsWith("]")))
     return{pre,post};}
   start=str.lastIndexOf("{",start-1);}
 }catch(e){}
 return null;}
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
async function readPinnedStrict(env,shared){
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
    return{data:shared?PINMEM.data:cloneIdx(PINMEM.data),pinId:pin.message_id,unchanged:true};
  const f=await mapi(env,`getFile?file_id=${encodeURIComponent(doc.file_id)}`);
  if(!f.ok)throw new Error("pinned index getFile failed");
  const r=await fetch(`https://${MH}/file/${"bo"+"t"}${mKey(env)}/${f.result.file_path}`);
  if(!r.ok)throw new Error("pinned index download failed");
  let _txt;
  if(/\.gz$/.test(doc.file_name||"")){
   _txt=await new Response(r.body.pipeThrough(new DecompressionStream("gzip"))).text();
  }else _txt=await r.text();
  const data=JSON.parse(_txt);
  if(!Array.isArray(data)||!data.length)throw new Error("pinned index unreadable");
  const _span=authSpan(_txt);
  PINMEM={pinId:pin.message_id,data,
    pre:_span?_span.pre:null,post:_span?_span.post:null};
  return{data:shared?data:cloneIdx(data),pinId:pin.message_id};
}
/* read-only callers keep the old soft behaviour (null on any failure) */
async function readPinned(env,shared){
  try{const p=await readPinnedStrict(env,shared);return p.empty?null:p;}catch(e){return null;}}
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
function noLinks(x){return unesc(String(x||"")).replace(/https?:\/\/\S+/gi," ").replace(/\\b[a-z0-9-]+\\.(?:com|net|org|io|app|me|ly)(?:\\/\\S*)?/gi," ").replace(/@[A-Za-z0-9_]{3,}/g," ").replace(BLOCKNAMES," ").replace(/\s+/g," ").trim();}
function cleanText(t){let s=String(t||"").split("\\n").filter(l=>!/uploaded by|join (our|the)|subscribe|follow us|credit:/i.test(l)&&!l.toLowerCase().includes("tele"+"gram")&&!l.toLowerCase().includes("chan"+"nel")).map(noLinks).filter(Boolean).join("\\n").trim();return s.length>40?s.slice(0,20000):"";}
const _cleanTextMemo=new WeakMap();
const _searchNormCache=new WeakMap();/* per-song normalized search haystacks: search re-normalized 6.5k titles/artists/albums per query (CPU/1102) */
function cleanTextOf(x){if(!x||typeof x!=="object")return cleanText(x&&x.text);
 let v=_cleanTextMemo.get(x);if(v===undefined){v=cleanText(x.text);_cleanTextMemo.set(x,v);}return v;}
function cleanTitle(t){let s=noLinks(String(t||"").replace(/🎧/g," ").replace(/📝.*$/s,""));
 s=s.replace(/\s*\(?\s*MP3\s*\d*K?\)?\s*$/i,"").replace(/\s*-\s*חדשות המוזיקה\s*$/,"").trim();
 return s||"YidMusic";}
/* Opaque public id: the real id names the source feed, so it never
   leaves the worker. Same hash in app.html migrates saved likes/history. */
const _tokCache=new Map();
function tok(id){const _hit=_tokCache.get(id);if(_hit)return _hit;
 let h1=0xdeadbeef,h2=0x41c6ce57;const s=String(id);
 for(let i=0;i<s.length;i++){const c=s.charCodeAt(i);h1=Math.imul(h1^c,2654435761);h2=Math.imul(h2^c,1597334677)}
 h1=Math.imul(h1^(h1>>>16),2246822507)^Math.imul(h2^(h2>>>13),3266489909);
 h2=Math.imul(h2^(h2>>>16),2246822507)^Math.imul(h1^(h1>>>13),3266489909);
 const _t="s"+(h2>>>0).toString(16).padStart(8,"0")+(h1>>>0).toString(16).padStart(8,"0");
 if(_tokCache.size>40000)_tokCache.clear();_tokCache.set(id,_t);return _t;}
function unesc(s){/* decode HTML entities stored in titles/artists/albums
   (&amp; showed literally in the API); &amp; last so &amp;lt; stays text */
 return String(s||"")
  .replace(/&#x([0-9a-f]+);/gi,(m,h)=>{const n=parseInt(h,16);
   return n>31&&n<0x110000?String.fromCodePoint(n):m;})
  .replace(/&#(\d+);/g,(m,d)=>{const n=+d;
   return n>31&&n<0x110000?String.fromCodePoint(n):m;})
  .replace(/&nbsp;/gi," ").replace(/&quot;/gi,'"')
  .replace(/&#39;|&apos;/gi,"'").replace(/&lt;/gi,"<")
  .replace(/&gt;/gi,">").replace(/&amp;/gi,"&");}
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
  const sm=seedMap();
  let merged=base.map(x=>{const sd=sm[x.id];if(!sd)return x;
    /* no spread when the seed has nothing to fill: a fresh object per
       song per refresh invalidated every WeakMap memo (title/artist,
       classification, counts) and made cold songs/sign-in 1102 */
    if(x.artist&&x.artists&&x.artists.length&&x.cover&&
       x.title&&!/^\d+ \d+$/.test(x.title))return x;
    return {...x,artist:x.artist||sd[0],artists:(x.artists&&x.artists.length)?x.artists:sd[1],
      cover:x.cover||sd[2],title:(x.title&&!/^\d+ \d+$/.test(x.title))?x.title:(sd[3]||x.title)};});
  if(fresh&&fresh.length){const map=new Map(merged.map(x=>[x.id,x]));
    for(const it of fresh){const old=map.get(it.id)||{};
      map.set(it.id,{...old,...it,artists:(old.artists&&old.artists[0]!=="YidMusic")?old.artists:it.artists,
        artist:(old.artist&&old.artist!=="YidMusic")?old.artist:it.artist,
        cover:old.cover||it.cover,cover_file_id:old.cover_file_id||it.cover_file_id,
        artist_img:old.artist_img||it.artist_img,artist_img_for:old.artist_img_for||it.artist_img_for,
        kids:old.kids,text:(old.text&&old.text.length>it.text.length)?old.text:it.text});}
    merged=[...map.values()];}
  return merged;}
async function cachedPreview(){
  if(AUTO.items)return AUTO.items;
  try{const c=await caches.default.match(PREVIEW_KEY);
    if(c){const d=await c.json();if(d&&d.items){AUTO={t:Date.now(),items:d.items,checked:d.checked,counts:d.counts||{}};return d.items;}}}catch(e){}
  return [];}
let REFRESHING=null;
async function refreshIdx(env,forcePreview,noScrape){
  /* CPU guard (2026-12-30 resource-limit): status/play must not re-clone,
     re-stringify, re-merge and recount the whole index per request */
  if(!forcePreview&&MEM.data&&Date.now()-MEM.t<45000)return MEM.data;
  if(REFRESHING)return REFRESHING;
  REFRESHING=(async()=>{
    const seq0=MEMSEQ;
    let base=null,basePin=null;
    try{const p=await readPinned(env,true);if(p){base=p.data;basePin=p.pinId;
      if(basePin)healthMark("index",true);
      if(p.unchanged&&MEM.data&&MEM.pinId===basePin){MEM.t=Date.now();
        if(!STATUSMEM||STATUSMEM.pinId!==basePin)try{storeStatus(realCounts(MEM.data),basePin);}catch(e){}
        return MEM.data;}}else healthMark("index",false);}catch(e){healthMark("index",false);}
    if(base&&MEM.pinId!==basePin){putIndexCache(base);}
    /* never replace a fresh pinned read with the older Cache-API copy
       (that served stale accounts/library after a save in this colo) */
    if(!base){const d=await readIndexCache();if(d)base=d;}
    if(!base)base=await getSeed();
    let fresh=[];try{fresh=noScrape?await cachedPreview():await freshPreview(forcePreview);}catch(e){}
    const merged=mergeIdx(base,fresh);
    /* a save adopted in this isolate while we refreshed is newer than
       the pin we read at the start: never regress MEM over it */
    if(MEMSEQ!==seq0&&MEM.data)return MEM.data;
    MEM={t:Date.now(),data:merged,pinId:basePin};
    if(!STATUSMEM||STATUSMEM.pinId!==basePin||
       Date.now()-STATUSMEM.at>300000)
     try{storeStatus(realCounts(merged),basePin);}catch(e){}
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
    const d=await readIndexCache();
    if(d){const merged=mergeIdx(d,await cachedPreview());
      if(!MEM.data||!MEM.pinId)MEM={t:Date.now(),data:merged,pinId:null};
      if(ctx)ctx.waitUntil(refreshIdx(env).catch(()=>{}));
      return merged;}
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
let FILEPATH=new Map();let FILEFAIL=new Map();let WARMOK=new Map();
let LOCATOR=new Map();let FILLING=new Map();/* module-level: survive across requests in an isolate */
async function filePath(env,fileId,ctx,fresh){
  const now=Date.now(),hit=FILEPATH.get(fileId);
  if(!fresh&&hit&&hit.exp>now){
    if(hit.exp-now<300000&&ctx&&!hit.refreshing){hit.refreshing=1;
      ctx.waitUntil(filePath(env,fileId,ctx,true).catch(()=>null));}
    return hit.path;}
  const key="https://yidmusic-index.internal/filepath/"+encodeURIComponent(fileId);
  if(!fresh){try{const c=await caches.default.match(key);
    if(c){const raw=await c.text();const bar=raw.indexOf("|");
      const ts=bar>0?+raw.slice(0,bar):now-1500000;
      const path=bar>0?raw.slice(bar+1):raw;
      if(path&&ts+3000000>now){FILEPATH.set(fileId,{path,exp:ts+3000000});return path;}}}catch(e){}}
  /* negative cache AFTER the cached-path check (2026-12-30 instant
     start): a transient getFile timeout used to 409 a playable song
     for 30-60s even when a valid cached path existed in this colo. */
  const fail=FILEFAIL.get(fileId);
  if(!fresh&&fail&&fail.exp>now)return null;
  let j=null;
  try{const ctl=new AbortController();const to=setTimeout(()=>ctl.abort(),1500);
    const r=await fetch(`https://${MH}/${"bo"+"t"}${mKey(env)}/getFile?file_id=${encodeURIComponent(fileId)}`,{signal:ctl.signal});
    clearTimeout(to);j=await r.json().catch(()=>null);
  }catch(e){FILEFAIL.set(fileId,{exp:now+5000});return null;}
  if(!j||!j.ok){const big=/too big|wrong file_id/i.test((j&&j.description)||"");/* dead file_id never heals: negative-cache 10min, repeat taps fail fast instead of 2s+ hedge rounds */
    FILEFAIL.set(fileId,{exp:now+(big?600000:15000),dead:big});return null;}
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
/* CPU slimming (2026-12-30 1102s): one serialization per index array,
   reused by upload + cache copy + backup instead of stringifying the
   whole index three times in one write request. */
const _idxStrMemo=new WeakMap();
function stringifyIdx(data){let v=_idxStrMemo.get(data);
  if(v===undefined){v=JSON.stringify(data);_idxStrMemo.set(data,v);}return v;}
/* Write snapshot without stringifying every entry: shallow copy per
   entry (nested arrays compared elementwise; __auth__ deep-compared
   as a string, it is the only entry mutated deep in place). */
function snapIdx(base){const m=new Map();
  for(const x of base)m.set(x.id,x.id==="__auth__"
    ?{id:x.id,_authStr:JSON.stringify(x)}:{...x});
  return m;}
function entryChanged(o,x){
  if(o._authStr!==undefined)return o._authStr!==JSON.stringify(x);
  const ko=Object.keys(o),kx=Object.keys(x);
  if(ko.length!==kx.length)return true;
  for(const k of kx){const a=o[k],b=x[k];
    if(a===b)continue;
    if(Array.isArray(a)&&Array.isArray(b)&&a.length===b.length
       &&a.every((v,i)=>v===b[i]))continue;
    return true;}
  return false;}
function diffIdx(snap,data){
  const upserts=[],deletes=[],baseById=new Map(),seen=new Set();
  const baseOf=o=>o._authStr!==undefined?JSON.parse(o._authStr):o;
  for(const x of data){seen.add(x.id);const o=snap.get(x.id);
    if(o===undefined)upserts.push(x);
    else if(entryChanged(o,x)){upserts.push(x);baseById.set(x.id,baseOf(o));}}
  for(const[id,o]of snap)if(!seen.has(id)){deletes.push(id);baseById.set(id,baseOf(o));}
  return{upserts,deletes,baseById};}
function rebaseDiff(diff,fresh){
  const eq=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
  const out=fresh.slice();/* shallow: entries replaced, never mutated */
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
      const users=(freshAuth.users||[]).slice();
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
        if(bu&&eq(fu,bu)&&!eq(fu,ou)){users[uPos.get(id)]=cloneIdx(ou);changed=true;}
        else if(bu&&!eq(fu,bu)&&!eq(fu,ou)){
          /* both sides changed this user (e.g. web + app sync): merge
             library data key-by-key by per-key timestamps instead of
             one side erasing the other */
          const merged=cloneIdx(fu);
          const mergeData=(target,ours,keyAtF,keyAtO)=>{
            const out=Object.assign({},target||{});
            for(const k of Object.keys(ours||{})){
              const oursNewer=((keyAtO||{})[k]||0)>=((keyAtF||{})[k]||0);
              if((k==="history"||k==="recent")&&
                 Array.isArray(out[k])&&Array.isArray(ours[k])&&
                 out[k].length&&ours[k].length){
               /* both played: union, newer side's order first --
                  an explicit clear (empty) still wins via oursNewer */
               const first=oursNewer?ours[k]:out[k];
               const second=oursNewer?out[k]:ours[k];
               out[k]=[...new Set([...first,...second])].slice(0,500);
               continue;}
              if(k==="playlists"&&Array.isArray(out[k])&&
                 Array.isArray(ours[k])){
               const byId=new Map(out[k].map(p=>[p.id,p]));
               for(const p of ours[k]){
                const ex=byId.get(p.id);
                if(!ex)byId.set(p.id,cloneIdx(p));
                else if((p.rev||0)>(ex.rev||0)||
                  ((p.rev||0)===(ex.rev||0)&&(p.updated||0)>(ex.updated||0)))
                 byId.set(p.id,cloneIdx(p));}
               out[k]=[...byId.values()].slice(0,100);
               continue;}
              if(k==="extra"&&out[k]&&ours[k]&&
                 typeof out[k]==="object"&&typeof ours[k]==="object"){
               out[k]=oursNewer?{...out[k],...cloneIdx(ours[k])}
                                :{...cloneIdx(ours[k]),...out[k]};
               continue;}
              if(oursNewer)out[k]=cloneIdx(ours[k]);}
            return out;};
          merged.data=mergeData(fu.data,ou.data,fu.dataKeyAt,ou.dataKeyAt);
          merged.dataKeyAt=Object.assign({},ou.dataKeyAt||{},fu.dataKeyAt||{});
          for(const k of Object.keys(ou.dataKeyAt||{}))
            merged.dataKeyAt[k]=Math.max(merged.dataKeyAt[k]||0,ou.dataKeyAt[k]||0);
          const profIds=new Set([...Object.keys(fu.dataByProfile||{}),
            ...Object.keys(ou.dataByProfile||{})]);
          if(profIds.size){merged.dataByProfile=Object.assign({},fu.dataByProfile||{});
            for(const p of profIds)merged.dataByProfile[p]=mergeData(
              (fu.dataByProfile||{})[p],(ou.dataByProfile||{})[p],
              ((fu.dataKeyAtByProfile||{})[p]),((ou.dataKeyAtByProfile||{})[p]));}
          merged.lastLogin=Math.max(fu.lastLogin||0,ou.lastLogin||0)||merged.lastLogin;
          /* account fields a concurrent sync must not erase: kids mode
             + PIN, profiles, notifications, wedding, tombstones.
             Three-way per field; both-changed kidsMode stays ON
             (safer), PIN by its set-time, wedding by rev. */
          for(const k of["name","email","photo","googleId","emailVerified",
              "disabled","plan","kidsPinClientHash"]){
           if(bu&&!eq(ou[k],bu[k])&&eq(fu[k],bu[k]))merged[k]=cloneIdx(ou[k]);}
          if(bu&&!eq(ou.kidsMode,bu.kidsMode)&&eq(fu.kidsMode,bu.kidsMode))
           merged.kidsMode=ou.kidsMode;
          else if(ou.kidsMode||fu.kidsMode)merged.kidsMode=true;
          if(bu&&!eq(ou.kidsPin,bu.kidsPin)&&
             (eq(fu.kidsPin,bu.kidsPin)||(ou.kidsPinAt||0)>=(fu.kidsPinAt||0))){
           merged.kidsPin=cloneIdx(ou.kidsPin);merged.kidsPinAt=ou.kidsPinAt;}
          if(bu&&!eq(ou.profiles,bu.profiles)&&eq(fu.profiles,bu.profiles))
           merged.profiles=cloneIdx(ou.profiles);
          else if(Array.isArray(fu.profiles)||Array.isArray(ou.profiles)){
           const _bp=new Map((bu&&bu.profiles||[]).map(x=>[x.id,x]));
           const _op=new Map((ou.profiles||[]).map(x=>[x.id,x]));
           const _fp=new Map((fu.profiles||[]).map(x=>[x.id,x]));
           for(const[pid2,bp2]of _bp)
            if(!_op.has(pid2)&&_fp.has(pid2)&&eq(_fp.get(pid2),bp2))_fp.delete(pid2);
           for(const[pid2,op2]of _op)
            if(!_fp.has(pid2)||(_bp.has(pid2)&&eq(_fp.get(pid2),_bp.get(pid2))))
             _fp.set(pid2,cloneIdx(op2));
           merged.profiles=[..._fp.values()];}
          merged.dataRev=Math.max(fu.dataRev||0,ou.dataRev||0)||merged.dataRev;
          {const _dr={...(fu.dataRevByProfile||{})};
           for(const[k,v]of Object.entries(ou.dataRevByProfile||{}))
            _dr[k]=Math.max(_dr[k]||0,v||0);
           if(Object.keys(_dr).length)merged.dataRevByProfile=_dr;}
          {const _tb={...(fu.playlistTombstones||{})};
           for(const[k,v]of Object.entries(ou.playlistTombstones||{}))
            if(!_tb[k]||(v.at||0)>(_tb[k].at||0))_tb[k]=v;
           if(Object.keys(_tb).length)merged.playlistTombstones=_tb;
           if(merged.data&&Array.isArray(merged.data.playlists))
            merged.data={...merged.data,playlists:merged.data.playlists
             .filter(p=>{const t=_tb[p.id];
              return !t||Date.now()-(t.at||0)<60000||
               (p.updated||0)>(t.pUpdated||0);})};}
          {const _tbp={...(fu.playlistTombstonesByProfile||{})};
           for(const[pid3,tb3]of Object.entries(
             ou.playlistTombstonesByProfile||{})){
            const cur3={...(_tbp[pid3]||{})};
            for(const[k,v]of Object.entries(tb3||{}))
             if(!cur3[k]||(v.at||0)>(cur3[k].at||0))cur3[k]=v;
            _tbp[pid3]=cur3;}
           if(Object.keys(_tbp).length)
            merged.playlistTombstonesByProfile=_tbp;}
          if(bu&&!eq(ou.notif,bu.notif)&&eq(fu.notif,bu.notif))
           merged.notif=cloneIdx(ou.notif);
          else if(fu.notif||ou.notif){
           const _fn=fu.notif||{},_on=ou.notif||{};
           merged.notif={seenAt:Math.max(_fn.seenAt||0,_on.seenAt||0),
            readKeys:[...new Set([...(_fn.readKeys||[]),...(_on.readKeys||[])])].slice(-200),
            prefs:{...(_on.prefs||{}),...(_fn.prefs||{})}};}
          if(bu&&!eq(ou.notifByProfile,bu.notifByProfile)&&
             eq(fu.notifByProfile,bu.notifByProfile))
           merged.notifByProfile=cloneIdx(ou.notifByProfile);
          if(bu&&!eq(ou.weddingPlanner,bu.weddingPlanner)&&
             (eq(fu.weddingPlanner,bu.weddingPlanner)||
              ((ou.weddingPlanner||{}).rev||0)>((fu.weddingPlanner||{}).rev||0)))
           merged.weddingPlanner=cloneIdx(ou.weddingPlanner);
          if(bu&&!eq(ou.weddingByProfile,bu.weddingByProfile)&&
             eq(fu.weddingByProfile,bu.weddingByProfile))
           merged.weddingByProfile=cloneIdx(ou.weddingByProfile);
          if(bu&&!eq(ou.playBatches,bu.playBatches))
           merged.playBatches=[...new Set([...(fu.playBatches||[]),
             ...(ou.playBatches||[])])].slice(-30);
          if(!eq(merged,fu)){users[uPos.get(id)]=merged;changed=true;}}}
      let settings={...(freshAuth.settings||{})};
      {const _bs=baseAuth.settings||{},_os=ourAuth.settings||{};
       for(const k of new Set([...Object.keys(_bs),...Object.keys(_os)])){
        if(eq(_os[k],_bs[k]))continue;/* we did not change it */
        if(eq(settings[k],_bs[k])||eq(settings[k],_os[k])){
         if(_os[k]===undefined)delete settings[k];
         else settings[k]=cloneIdx(_os[k]);changed=true;}}}
      /* feedback merges item-by-item like users, so a concurrent ingest
         or signup can never eat a feedback (or resurrect a deleted one) */
      const feedback=(freshAuth.feedback||[]).slice();
      let fPos=new Map(feedback.map((x,j)=>[x.id,j]));
      const baseFb=new Map((baseAuth.feedback||[]).map(x=>[x.id,x]));
      const ourFb=new Map((ourAuth.feedback||[]).map(x=>[x.id,x]));
      for(const[id,bf]of baseFb)
        if(!ourFb.has(id)&&fPos.has(id)){/* our delete wins over a concurrent edit */
          feedback.splice(fPos.get(id),1);changed=true;
          fPos=new Map(feedback.map((x,j)=>[x.id,j]));}
      for(const[id,of]of ourFb){
        if(!fPos.has(id)){feedback.push(cloneIdx(of));changed=true;
          fPos.set(id,feedback.length-1);continue;}
        const ff=feedback[fPos.get(id)],bf=baseFb.get(id);
        if(bf&&eq(ff,bf)&&!eq(ff,of)){feedback[fPos.get(id)]=cloneIdx(of);changed=true;}}
      feedback.sort((a,b)=>(b.at||0)-(a.at||0));
      /* comments merge item-by-item the same way */
      const comments=(freshAuth.comments||[]).slice();
      let cPos=new Map(comments.map((x,j)=>[x.id,j]));
      const baseCm=new Map((baseAuth.comments||[]).map(x=>[x.id,x]));
      const ourCm=new Map((ourAuth.comments||[]).map(x=>[x.id,x]));
      for(const[id,bc]of baseCm)
        if(!ourCm.has(id)&&cPos.has(id)){/* our delete wins over a concurrent like */
          comments.splice(cPos.get(id),1);changed=true;
          cPos=new Map(comments.map((x,j)=>[x.id,j]));}
      for(const[id,oc]of ourCm){
        if(!cPos.has(id)){comments.push(cloneIdx(oc));changed=true;
          cPos.set(id,comments.length-1);continue;}
        const fc=comments[cPos.get(id)],bc=baseCm.get(id);
        if(bc&&eq(fc,bc)&&!eq(fc,oc)){comments[cPos.get(id)]=cloneIdx(oc);changed=true;}
        else if(bc&&!eq(fc,bc)&&!eq(fc,oc)){
          const _bl=new Set(bc.likes||[]),_ol=new Set(oc.likes||[]);
          const likes=[...new Set([...(fc.likes||[]),
            ...[..._ol].filter(x=>!_bl.has(x))])]
            .filter(x=>!(_bl.has(x)&&!_ol.has(x)));/* unlike sticks */
          if(!eq(likes,fc.likes||[])){comments[cPos.get(id)]={...fc,likes};changed=true;}}}
      comments.sort((a,b)=>(b.at||0)-(a.at||0));
      /* shared playlists merge item-by-item like feedback/comments;
         higher rev wins when both sides edited the same share */
      const playlists=(freshAuth.playlists||[]).slice();
      let pPos=new Map(playlists.map((x,j)=>[x.id,j]));
      const basePl=new Map((baseAuth.playlists||[]).map(x=>[x.id,x]));
      const ourPl=new Map((ourAuth.playlists||[]).map(x=>[x.id,x]));
      for(const[id,bp]of basePl)
        if(!ourPl.has(id)&&pPos.has(id)){/* our revoke wins over a concurrent update: a turned-off link stays off */
          playlists.splice(pPos.get(id),1);changed=true;
          pPos=new Map(playlists.map((x,j)=>[x.id,j]));}
      for(const[id,op]of ourPl){
        if(!pPos.has(id)){playlists.push(cloneIdx(op));changed=true;
          pPos.set(id,playlists.length-1);continue;}
        const fp=playlists[pPos.get(id)],bp=basePl.get(id);
        if(bp&&eq(fp,bp)&&!eq(fp,op)){playlists[pPos.get(id)]=cloneIdx(op);changed=true;}
        else if((op.rev||0)>(fp.rev||0)||((op.rev||0)===(fp.rev||0)&&(op.updated||0)>(fp.updated||0))){playlists[pPos.get(id)]=cloneIdx(op);changed=true;}}
      /* charts: counters merge by max (a concurrent batch can lose a
         few plays, never invent or erase the whole chart) */
      const charts={...(freshAuth.charts||{})};
      for(const[id,oc]of Object.entries(ourAuth.charts||{})){
        const fc=charts[id];
        if(!fc){charts[id]=cloneIdx(oc);changed=true;continue;}
        const m={p:Math.max(fc.p||0,oc.p||0),s:Math.max(fc.s||0,oc.s||0),
          last:Math.max(fc.last||0,oc.last||0),m:{},d:{}};
        for(const k of new Set([...Object.keys(fc.m||{}),...Object.keys(oc.m||{})]))
          m.m[k]=Math.max((fc.m||{})[k]||0,(oc.m||{})[k]||0);
        for(const k of new Set([...Object.keys(fc.d||{}),...Object.keys(oc.d||{})]))
          m.d[k]=Math.max((fc.d||{})[k]||0,(oc.d||{})[k]||0);
        if(!eq(m,fc)){charts[id]=m;changed=true;}}
      /* song likes: three-way set merge (an unlike must not resurrect) */
      const songLikes={...(freshAuth.songLikes||{})};
      for(const[id,ol]of Object.entries(ourAuth.songLikes||{})){
        const fl=songLikes[id]||{users:[]};
        const _bu=new Set(((baseAuth.songLikes||{})[id]||{}).users||[]);
        const _ou=new Set(ol.users||[]);
        const usersU=[...new Set([...(fl.users||[]),
          ...[..._ou].filter(x=>!_bu.has(x))])]
          .filter(x=>!(_bu.has(x)&&!_ou.has(x)));
        if(!eq(usersU,fl.users||[])){songLikes[id]={users:usersU};changed=true;}}
      out[i]={id:"__auth__",auth:{...freshAuth,users,settings,feedback,comments,playlists,charts,songLikes}};
      continue;}
    if(!pos.has(up.id)){out.unshift(cloneIdx(up));changed=true;reindex();continue;}
    const curE=out[pos.get(up.id)],baseE=diff.baseById.get(up.id);
    /* replace only if the fresh entry is still the base version (our
       change was lost); if someone else edited it, their version stays
       and the id is present either way -- no song is lost */
    if(baseE&&eq(curE,baseE)&&!eq(curE,up)){
      out[pos.get(up.id)]=cloneIdx(up);changed=true;}}
  return{data:out,changed};}
async function uploadIndexDoc(env,data,parts){
  const form=new FormData();
  form.append("chat_id",libId(env));
  form.append("caption","YIDMUSIC_INDEX \u2014 do not delete, this pinned file is the song list");
  const _plain=new Blob(parts||[stringifyIdx(data)],{type:"application/json"});
  const _gz=await new Response(_plain.stream().pipeThrough(new CompressionStream("gzip"))).blob();
  form.append("document",_gz,"yidmusic-index.json.gz");
  const sent=await mapi(env,"sendDocument",{method:"POST",body:form});
  if(!sent.ok){const e=new Error("index upload failed");
   const ra=sent.parameters&&sent.parameters.retry_after;
   if(ra)e.retryAfter=+ra;throw e;}
  return sent.result.message_id;}
async function adoptPinned(pinId,data){
  const _str=_idxStrMemo.get(data);
  const _span=_str?authSpan(_str):null;
  PINMEM={pinId,data,pre:_span?_span.pre:null,post:_span?_span.post:null};
  MEM={t:Date.now(),data:mergeIdx(data,AUTO.items||[]),pinId};MEMSEQ++;
  putIndexCache(data);
  try{storeStatus(realCounts(MEM.data),pinId);}catch(e){}}
/* Auth-only adopt: songs did not change, so no merge/recount/gzip.
   MEM keeps its array (song memos stay warm); only its __auth__
   entry is swapped and per-array payload caches are dropped. */
function adoptPinnedAuth(pinId,data,pre,post){
  if(pre==null){const _s=_idxStrMemo.get(data);
   const _sp=_s?authSpan(_s):null;
   if(_sp){pre=_sp.pre;post=_sp.post;}}
  PINMEM={pinId,data,pre:pre||null,post:post||null};
  const authEntry=data.find(x=>x.id==="__auth__");
  if(MEM.data&&authEntry){
   const i=MEM.data.findIndex(x=>x.id==="__auth__");
   if(i>=0)MEM.data[i]=authEntry;else MEM.data.push(authEntry);
   MEM.pinId=pinId;MEM.t=Date.now();MEMSEQ++;
   try{_songsCache.delete(MEM.data);_metaCache.delete(MEM.data);}catch(e){}
   _kindsCache={list:null,val:null};
   try{AUTHCACHE={list:null,auth:null};}catch(e){}
  }else{
   MEM={t:Date.now()-60000,data,pinId};MEMSEQ++;}}
function assertAuthNoShrink(beforeAuth,afterAuth){
  const b=beforeAuth||{},a=afterAuth||{};
  const n=(o,k)=>(o[k]||[]).length;
  if(n(b,"users")>0&&n(a,"users")===0)
   throw new Error("refusing save: all accounts would be lost");
  if(n(b,"users")-n(a,"users")>2)
   throw new Error("refusing save: accounts would shrink");
  if(n(b,"feedback")-n(a,"feedback")>10)
   throw new Error("refusing save: feedback would shrink");
  if(n(b,"comments")-n(a,"comments")>10)
   throw new Error("refusing save: comments would shrink");
  if(n(b,"playlists")-n(a,"playlists")>10)
   throw new Error("refusing save: shared playlists would shrink");
  for(const x of b.users||[])
   if(isVerifiedAdmin(x)&&!(a.users||[]).some(y=>y.id===x.id&&isVerifiedAdmin(y)))
    throw new Error("refusing save: verified admin account would be lost");}
async function readPinnedRetry(env,shared){
  let err;
  for(let i=0;i<4;i++){
    try{return await readPinnedStrict(env,shared);}catch(e){err=e;
      await sleepMs(400*(i+1)+Math.random()*300);}}
  throw err;}
/* Shrink guard (2026-12-29): refuse any save that would drastically
   shrink the library/accounts/feedback vs the fresh pin it merges
   over -- the seed-overwrite signature. Normal deletes are small
   (dedupe batches ~53, admin deletes one user/feedback at a time);
   a hiccup overwrite drops thousands of songs and every user. */
function idxCounts(data){
  let auth={},songs=0,hasAuth=false;
  for(const x of data||[]){if(x.id==="__auth__"){hasAuth=true;auth=x.auth||{};}else songs++;}
  return{songs,
    users:(auth.users||[]).length,feedback:(auth.feedback||[]).length,comments:(auth.comments||[]).length,playlists:(auth.playlists||[]).length,
    hasAuth,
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
  if(b.playlists-a.playlists>10)throw new Error("refusing save: shared playlists would shrink "+b.playlists+" -> "+a.playlists);
  for(const id of b.adminIds)
    if(!a.adminIds.includes(id))throw new Error("refusing save: verified admin account would be lost");}
/* Rotating snapshot: at most ~once/hour/colo, an unpinned copy of the
   index in the library (caption YIDMUSIC_INDEX_BACKUP <iso>) so even a
   bad pin is recoverable. Every save already leaves its doc in the
   feed history; this makes a labelled, findable restore point. */
let LASTBACKUP=0;
async function maybeBackup(env,data,ctx,force){
  const now=Date.now();if(!force&&now-LASTBACKUP<3600000)return;
  try{const c=await caches.default.match("https://yidmusic-index.internal/last-backup");
    if(c){const t=+(await c.text());if(!force&&now-t<3600000){LASTBACKUP=t;return;}}}catch(e){}
  LASTBACKUP=now;
  const job=(async()=>{
    const form=new FormData();
    form.append("chat_id",libId(env));
    form.append("caption","YIDMUSIC_INDEX_BACKUP "+new Date(now).toISOString()+" — restore point, do not pin unless recovering");
    form.append("document",new Blob([stringifyIdx(data)],{type:"application/json"}),
      "yidmusic-index-backup.json");
    const sent=await mapi(env,"sendDocument",{method:"POST",body:form});
    if(sent&&sent.ok)try{await caches.default.put(
      "https://yidmusic-index.internal/last-backup",
      new Response(String(now),{headers:{"cache-control":"max-age=3600"}}));}catch(e){}
    else LASTBACKUP=0; /* failed snapshot: next save retries */
  })().catch(()=>{LASTBACKUP=0;});
  if(ctx)ctx.waitUntil(job);else await job;}
async function transactIndex(env,apply,opts){
  return withWriteLock(async()=>{try{
    const authOnly=!!(opts&&opts.authOnly);
    /* authOnly (every user save): shared pinned array, shallow slice,
       only the __auth__ entry is replaced by saveAuth -- no whole-
       catalog clone/snap/diff. Other writers keep the clone path. */
    const pinned=await readPinnedRetry(env,authOnly);
    let base=authOnly?pinned.data.slice():pinned.data;
    if(opts&&opts.normalize)base=base.map(idxNorm);
    const snap=authOnly?null:snapIdx(base);
    const baseAuthEntry=authOnly?base.find(x=>x.id==="__auth__"):null;
    const baseAuthStr=authOnly?JSON.stringify(baseAuthEntry||null):null;
    const applied=await apply(base);
    let data=applied.data,basePin=pinned.pinId;
    let diff;
    if(authOnly){
      const newAuthEntry=data.find(x=>x.id==="__auth__");
      if(!newAuthEntry)throw new Error("refusing save: accounts entry would be lost");
      if(JSON.stringify(newAuthEntry)===baseAuthStr)
        return{...applied,total:base.length,noop:true};
      if(!(opts&&opts.allowShrink))assertAuthNoShrink(baseAuthEntry&&baseAuthEntry.auth,newAuthEntry.auth);
      diff={upserts:[newAuthEntry],deletes:[],
        baseById:new Map([["__auth__",baseAuthEntry||{id:"__auth__",auth:{users:[],settings:{}}}]])};
    }else{
      assertNoShrink(base,data,opts&&opts.maxDrop);
      diff=diffIdx(snap,data);
      if(!diff.upserts.length&&!diff.deletes.length)
        return{...applied,total:base.length,noop:true};
    }
    let lastErr=null;
    for(let attempt=0;attempt<8;attempt++){
      try{
        let parts=null;
        if(authOnly&&PINMEM.pinId===basePin&&PINMEM.pre!=null){
          const ae=data.find(x=>x.id==="__auth__");
          if(ae)parts=[PINMEM.pre,JSON.stringify(ae),PINMEM.post];}
        const mid=await uploadIndexDoc(env,data,parts);
        const now=await readPinnedRetry(env,true);/* check read: no clone */
        if(now.pinId!==basePin){
          const reb=rebaseDiff(diff,now.data);
          if(authOnly&&!(opts&&opts.allowShrink))assertAuthNoShrink(
            (now.data.find(x=>x.id==="__auth__")||{}).auth,
            (reb.data.find(x=>x.id==="__auth__")||{}).auth);
          else assertNoShrink(now.data,reb.data,opts&&opts.maxDrop);
          if(!reb.changed){
            if(authOnly)adoptPinnedAuth(now.pinId,now.data,PINMEM.pre,PINMEM.post);
            else await adoptPinned(now.pinId,now.data);
            return{...applied,total:now.data.length,conflict:"already-merged"};}
          data=reb.data;basePin=now.pinId;
          await sleepMs(150+Math.random()*350);continue;}
        const pinRes=await mapi(env,`pinChatMessage?chat_id=${encodeURIComponent(libId(env))}&message_id=${mid}&disable_notification=true`);
        if(!pinRes.ok)throw new Error("index pin failed");
        healthMark("index",true);
        if(basePin&&basePin!==mid)
          await mapi(env,`unpinChatMessage?chat_id=${encodeURIComponent(libId(env))}&message_id=${basePin}`).catch(()=>{});
        if(authOnly)adoptPinnedAuth(mid,data,
          parts?parts[0]:PINMEM.pre,parts?parts[2]:PINMEM.post);
        else{await adoptPinned(mid,data);
          await maybeBackup(env,data,opts&&opts.ctx);}
        await sleepMs(authOnly?500:900);
        const after=await readPinnedRetry(env,true).catch(()=>null);
        if(!after||after.pinId===mid)
          return{...applied,total:data.length};
        const reb=rebaseDiff(diff,after.data);
        if(authOnly&&!(opts&&opts.allowShrink))assertAuthNoShrink(
          (after.data.find(x=>x.id==="__auth__")||{}).auth,
          (reb.data.find(x=>x.id==="__auth__")||{}).auth);
        else assertNoShrink(after.data,reb.data,opts&&opts.maxDrop);
        if(!reb.changed){
          if(authOnly)adoptPinnedAuth(after.pinId,after.data,PINMEM.pre,PINMEM.post);
          else await adoptPinned(after.pinId,after.data);
          return{...applied,total:after.data.length,conflict:"already-merged"};}
        data=reb.data;basePin=after.pinId;
        await sleepMs(150+Math.random()*350);
      }catch(e){lastErr=e;
        /* transient media error / flood limit: back off and retry;
           if our pin already landed, the retry rebases to a no-op */
        if(e&&e.retryAfter)
          await sleepMs(Math.min(e.retryAfter*1000,15000)+Math.random()*500);
        else await sleepMs(600*(attempt+1)+Math.random()*500);}}
    throw lastErr||new Error("index write contention, please retry");
   }catch(e){healthMark("index",false);throw e;}});}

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
async function sessionCookie(env,user,pid,kids){
 /* email/name/iat inside the HMAC-signed payload: a just-signed-in user
    whose account has not propagated to a stale isolate index yet is
    still provably themselves (signature), instead of a flaky 401 that
    made covers grey and playback skip. Admin is never granted from the
    payload alone (no googleId/emailVerified in it). */
 const payload=b64u(new TextEncoder().encode(JSON.stringify(
  {uid:user.id,email:user.email||"",name:user.name||"",pid:pid||"default",
   kids:kids===undefined?!!user.kidsMode:!!kids,iat:Date.now(),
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
let DOAUTH={t:0,rev:0,auth:null};
function authOf(list){if(DOAUTH.auth)return DOAUTH.auth;
 if(AUTHCACHE.list===list&&AUTHCACHE.auth)return AUTHCACHE.auth;
 const e=(list||[]).find(x=>x.id===AUTH_ID);
 const auth=(e&&e.auth)||{users:[],settings:{allowSignup:true,maintenance:false}};
 AUTHCACHE={list,auth};return auth;}
/* User data lives in a Durable Object (2027-01-01 round-2 audit):
   every save used to re-upload the whole 8MB pinned catalog doc and
   pin-races with the copier lost accounts/history (a just-signed-up
   user vanished). The DO is single-threaded + CAS by rev: a save is
   one small atomic write, never touching the catalog. Seeded once
   from the index __auth__ entry; catalog writers no longer own auth. */
function authStub(env){
 if(!env.AUTH_DO)return null;
 return env.AUTH_DO.get(env.AUTH_DO.idFromName("auth"));}
async function authFresh(env,force){
 const stub=authStub(env);if(!stub)return null;
 try{return await authFreshInner(env,force,stub);}
 catch(e){healthMark("auth",false);throw e;}}
async function authFreshInner(env,force,stub){
 if(!force&&DOAUTH.auth&&Date.now()-DOAUTH.t<3000)return DOAUTH;
 let r=await stub.fetch("https://auth/get");
 let d=await r.json();
 if(!d.auth){
  const pin=await readPinned(env,true).catch(()=>null);
  const entry=pin&&pin.data.find(x=>x.id===AUTH_ID);
  const seed=(entry&&entry.auth)||{users:[],settings:{allowSignup:true,maintenance:false}};
  r=await stub.fetch("https://auth/seed",{method:"POST",
   headers:{"content-type":"application/json"},body:JSON.stringify({auth:seed})});
  d=await r.json();}
 DOAUTH={t:Date.now(),rev:d.rev,auth:d.auth};
 healthMark("auth",true);
 return DOAUTH;}
async function saveAuth(env,mutate,opts){
 const stub=authStub(env);
 if(!stub){
  let out;
  await transactIndex(env,async cur=>{
   let i=cur.findIndex(x=>x.id===AUTH_ID);
   if(i<0){cur.push({id:AUTH_ID,auth:{users:[],settings:{allowSignup:true,maintenance:false}}});i=cur.length-1;}
   const auth=JSON.parse(JSON.stringify(cur[i].auth||{users:[],settings:{}}));
   out=await mutate(auth);
   auth.users=(auth.users||[]).filter(x=>String(x.email||"").toLowerCase()!=="test@yidmusic.test");
   for(const x of auth.users)x.role=roleOf(x);
   cur[i]={id:AUTH_ID,auth};
   return{data:cur};},{authOnly:true,ctx:opts&&opts.ctx,
    allowShrink:!!(opts&&opts.allowShrink)})
   .then(v=>{healthMark("save",true);return v;},
         e=>{healthMark("save",false);throw e;});
  return out;}
 let lastErr=null;
 for(let attempt=0;attempt<8;attempt++){
  const cur=await authFresh(env,true);
  const auth=JSON.parse(JSON.stringify(cur.auth||{users:[],settings:{}}));
  const out=await mutate(auth);
  auth.users=(auth.users||[]).filter(x=>String(x.email||"").toLowerCase()!=="test@yidmusic.test");
  for(const x of auth.users)x.role=roleOf(x);
  if(!(opts&&opts.allowShrink))assertAuthNoShrink(cur.auth,auth);
  const r=await stub.fetch("https://auth/put",{method:"POST",
   headers:{"content-type":"application/json"},
   body:JSON.stringify({rev:cur.rev,auth})});
  if(r.status===409){lastErr=new Error("auth write conflict");continue;}
  if(!r.ok){healthMark("save",false);throw new Error("auth save failed");}
  const d=await r.json();
  DOAUTH={t:Date.now(),rev:d.rev,auth};
  AUTHSESS.clear();healthMark("save",true);
  return out;}
 healthMark("save",false);
 throw lastErr||new Error("auth save contention");}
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
  try{await authFresh(env,false);}catch(e){}
  let auth=authOf(await idx(env,false,ctx));
  let user=auth.users.find(x=>x.id===d.uid);
  if(!user&&d.email&&d.iat&&Date.now()-d.iat<600000){
    /* signed-in minutes ago, account not yet in this isolate's index:
       trust the signature, refresh in background. After 10 minutes a
       missing user goes through the strict read below, so deletion /
       disabling still takes effect. */
    if(ctx)ctx.waitUntil(refreshIdx(env,false,true).catch(()=>{}));
    user={id:d.uid,email:d.email,name:d.name||"",role:"user",created:d.iat};}
  if(!user){/* another colo may hold a stale index without this user:
     one fresh pinned read (never the preview scrape) before rejecting.
     5s, not 1.5s: the old race returned the stale index and 401'd
     valid sessions intermittently (grey covers, skipped songs). */
    auth=authOf(await idxFresh(env,ctx,5000));
    user=auth.users.find(x=>x.id===d.uid);}
  if(user)user.role=roleOf(user);
  const pid=(user&&(user.profiles||[]).some(p=>p.id===d.pid))?d.pid:"default";
  const val=(user&&!user.disabled)?{user,auth,pid,kidsClaim:!!d.kids}:null;
  if(val){if(AUTHSESS.size>500)AUTHSESS.clear();
    AUTHSESS.set(m[1],{val,exp:Date.now()+60000});}
  return val;
 }catch(e){return null;}}
/* Instant-start stream auth (2026-12-30): a play used to wait for
   currentUser -> idx() before the prefix cache was even checked, so a
   cold isolate parsed/refreshed the whole index (seconds, 1102 risk)
   before serving bytes already cached at the edge. For stream/warm
   only, a valid HMAC-signed, unexpired, non-Kids session is enough to
   start; when the index is already in memory we still enforce
   disabled/maintenance/Kids-profile from it, and Kids-claim sessions
   always take the full path. Unsigned requests still 401 below. */
async function streamAuthFast(env,req){
 const m=(req.headers.get("cookie")||"").match(/ym_session=([^;]+)/);
 if(!m)return null;
 const cached=AUTHSESS.get(m[1]);
 if(cached&&cached.exp>Date.now()&&cached.val&&!kidsOn(cached.val))
   return cached.val;
 const [payload,sig]=m[1].split(".");if(!payload||!sig)return null;
 try{const ok=await crypto.subtle.verify("HMAC",await hmacKey(env),ub64u(sig),
   new TextEncoder().encode(payload));if(!ok)return null;
  const d=JSON.parse(new TextDecoder().decode(ub64u(payload)));
  if(!d.uid||d.exp<Date.now()||d.kids)return null;
  if(MEM.data){const auth=authOf(MEM.data);
   const user=(auth.users||[]).find(x=>x.id===d.uid);
   if(!user||user.disabled)return null;
   const st=auth.settings||{};
   if(st.maintenance&&!isVerifiedAdmin(user))return null;
   const pid=(user.profiles||[]).some(p=>p.id===d.pid)?d.pid:"default";
   const val={user,auth,pid,kidsClaim:false};
   if(kidsOn(val))return null;
   return val;}
  return{user:{id:d.uid,email:d.email||"",name:d.name||"",role:"user"},
   auth:{users:[],settings:{}},pid:d.pid||"default",kidsClaim:false,_fast:true};
 }catch(e){return null;}}
const pubUser=u=>u?{id:u.id,name:u.name,email:u.email,role:roleOf(u),
 photo:u.photo||null,google:!!u.googleId}:null;
/* Share links must never carry the private dispatch host: a link
   made while the owner is on that host would hand its address to
   every recipient. Any workers.dev host other than the public one
   maps to the public origin; a real custom domain passes through. */
const PUBLIC_ORIGIN="https://yidmusic."+"yeshiva"+"315.workers.dev";
const publicOrigin=u=>(u.hostname.endsWith(".workers.dev")&&
 u.origin!==PUBLIC_ORIGIN)?PUBLIC_ORIGIN:u.origin;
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
const PROMO_RE=/discount|% off|\\bsale\\b|promo|advertis|commercial|announcement|coming soon|official trailer|\\btrailer\\b|tickets?|festival|\\bnews\\b|election|protest|police|gaza|trump|mayor|food for thought|giveaway|raffle|fundrais|campaign|interview|behind the scenes|making of|\\bshiur\\b|\\bspeech\\b|lecture|פרסומת|טריילר|ראיון|חדשות|הודעה|כרטיסים|הנחה|מבצע|הגרלה|שיעור|דרשה|נאום|קמפיין/i;
const SAMPLE_RE=/album sampler|sampler|\\bsample\\b|\\bpreview\\b|\\bteaser\\b|\\bsnippet\\b|טעימה/i;
/* a real music video: video kind, not a sampler, no promo/other title,
   music-video length when known. Promo/other videos keep cls=video
   but carry tags promo/other so every client excludes them from
   Videos; only a true sampler/preview is cls=sample. */
const isMusicVideoItem=(x,title)=>x.kind==="video"&&!SAMPLE_RE.test(title||"")
 &&!PROMO_RE.test(title||"")
 &&(!x.duration||(x.duration>=35&&x.duration<=1800));
/* Singer canonical names (2026-12-29): EN/HE/Yiddish spellings of the same
   singer -> ONE name, so singer pages and albums never split (e.g. Shmuel +
   שמואל, Hershy Bleich + הערשי בלייך). Keys are normA() forms; values are the
   artist-directory heName, except the long-standing Yiddish spellings already shown
   (אברהם פריעד etc.) which stay. Built only from singers evidenced in
   seed.json / Drive album folders / prior ALIAS, matched in the artist directory
   (2597). Unknown names pass through unchanged; 'YidMusic' stays honest. */
const normA=x=>String(x||"").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f\u0591-\u05c7]/g,"").replace(/^(הרב|רבי|rabbi)\s+/,"").replace(/[^a-z0-9\u0590-\u05ff]+/g," ").trim();
const CANON={"duvid feder":"דוד פעדער","דוד פעדער":"דוד פעדער","zanvil weinberger":"זיינוויל וויינבערגער","זאנוויל וויינברגר":"זיינוויל וויינבערגער","abish brodt":"אביש בראדט","אביש בראדט":"אביש בראדט","ahrele samet":"אהר'לע סאמעט","אהר לע סאמעט":"אהר'לע סאמעט","8th day":"להקת יום השמיני","להקת יום השמיני":"להקת יום השמיני","akiva gelb":"עקיבא געלב","עקיבא געלב":"עקיבא געלב","ari samet":"ארי סאמעט","ארי סאמעט":"ארי סאמעט","amram adar":"עמרם אדר","עמרם אדר":"עמרם אדר","ari goldwag":"ארי גולדוואג","ארי גולדוואג":"ארי גולדוואג","ari hill":"ארי היל","ארי היל":"ארי היל","avraham chaim green":"אברהם חיים גרין","אברהם חיים גרין":"אברהם חיים גרין","avraham fried":"אברהם פריעד","אברהם פריד":"אברהם פריעד","avreimi moshkovitz":"אברימי מושקוביץ","אברימי מושקוביץ":"אברימי מושקוביץ","avrum shmuel wieder":"אברהם שמואל ווידער","אברהם שמואל ווידער":"אברהם שמואל ווידער","avrum mordche schwartz":"אברהם מרדכי שווארץ","אברהם מרדכי שווארץ":"אברהם מרדכי שווארץ","avrumi weinberg":"אברומי וינברג","אברומי וינברג":"אברומי וינברג","baruch levine":"ברוך לוין","ברוך לוין":"ברוך לוין","benny friedman":"בני פרידמן","בני פרידמן":"בני פרידמן","beri weber":"בערי וועבער","בערי וועבער":"בערי וועבער","bobov":"באבוב","באבוב":"באבוב","chaim green":"חיים גרין","חיים גרין":"חיים גרין","chaim gold":"חיים גולד","חיים גולד":"חיים גולד","chaim meir erps cme":"חיים מאיר ערפס","חיים מאיר ערפס":"חיים מאיר ערפס","chaim shlomo mayesz":"חיים שלמה מאיעס","חיים שלמה מאיעס":"חיים שלמה מאיעס","chili genuth":"חילי גענוד","חילי גענוד":"חילי גענוד","don stern":"דן שטערן","דן שטערן":"דן שטערן","dovy meisels":"דובי מייזעלס","דובי מייזעלס":"דובי מייזעלס","dudi kalish":"דודי קאליש","דודי קאליש":"דודי קאליש","dudi knopfler":"דודי קנאפלער","דודי קנאפלער":"דודי קנאפלער","duvid pinches roth":"דוד פינחס ראטה","דוד פינחס ראטה":"דוד פינחס ראטה","hanan ben ari":"חנן בן ארי","חנן בן ארי":"חנן בן ארי","harel tal":"הראל טל","הראל טל":"הראל טל","hershy weinberger":"הערשי וויינבערגער","הערשי וויינבערגער":"הערשי וויינבערגער","isaac honig":"אייזיק האניג","אייזיק האניג":"אייזיק האניג","joey newcomb":"יוסף ניוקומב","יוסף ניוקומב":"יוסף ניוקומב","leiby moskowitz":"לייבי מאשקאוויטש","לייבי מאשקאוויטש":"לייבי מאשקאוויטש","leiby wieder":"לייבי ווידער","לייבי ווידער":"לייבי ווידער","levy falkowitz":"לוי פאלקאוויטש","לוי פאלקאוויטש":"לוי פאלקאוויטש","lipa schmeltzer":"ליפא שמעלצער","ליפא שמעלצר":"ליפא שמעלצער","matt dubb":"מאט דאב","מאט דאב":"מאט דאב","menachem moskowitz":"מנחם מאשקאוויטש","מנחם מאשקאוויטש":"מנחם מאשקאוויטש","mendel roth":"מענדל ראטה","מענדל ראטה":"מענדל ראטה","mendy weiss":"מענדי ווייס","מענדי ווייס":"מענדי ווייס","michoel schnitzler":"מיכאל שניצלער","מיכאל שניצלר":"מיכאל שניצלער","moshe damen":"משה דמן","משה דמן":"משה דמן","moshe eisenberg":"משה אייזנבערג","משה אייזנבערג":"משה אייזנבערג","moshe goldman":"משה גאלדמאן","משה גאלדמאן":"משה גאלדמאן","moshe klein":"משה קליין","משה קליין":"משה קליין","moshe laufer":"משה לאופר","משה לאופר":"משה לאופר","moshe shtekel":"משה שטעקל","משה שטעקל":"משה שטעקל","moshi mendelson":"מוישי מנדלסון","מוישי מנדלסון":"מוישי מנדלסון","moshe tischler":"משה טישלר","משה טישלר":"משה טישלר","moshy kraus":"משה קרויס","משה קרויס":"משה קרויס","motty ilowitz":"מאטי אילאוויטש","מאטי אילאוויטש":"מאטי אילאוויטש","motty atias":"מאטי אטיאס","מאטי אטיאס":"מאטי אטיאס","naftali blumenthal":"נפתלי בלומנטל","נפתלי בלומנטל":"נפתלי בלומנטל","nussy fuchs":"נותי פוקס","נותי פוקס":"נותי פוקס","pini einhorn":"פיני איינהורן","פיני איינהורן":"פיני איינהורן","satmar":"סאטמאר","סאטמאר":"סאטמאר","shai abramson":"שי אברמסון","שי אברמסון":"שי אברמסון","shimmy engel":"שמעי ענגעל","שמעי ענגעל":"שמעי ענגעל","shir v shevach":"שיר ושבח","שיר ושבח":"שיר ושבח","shloime gertner":"שלומי גערטנער","שלומי גרטנר":"שלומי גערטנער","shlomo yakov weber":"שלמה יעקב וועבער","שלמה יעקב וועבער":"שלמה יעקב וועבער","shmuel":"שמואל","שמואל":"שמואל","shmueli ungar":"שמואלי אונגאר","שמילי אונגר":"שמואלי אונגאר","shmulik sukkot":"שמוליק סוכות","שמוליק סוכות":"שמוליק סוכות","shulem saal":"שלום סאאל","שלום סאאל":"שלום סאאל","sruly green":"שרולי גרין","שרולי גרין":"שרולי גרין","tzali gold":"בצלאל גאלד","בצלאל גאלד":"בצלאל גאלד","velvel feldman":"וועלוול פעלדמאן","וועלוול פעלדמאן":"וועלוול פעלדמאן","yaakov shwekey":"יעקב שוואקי","יעקב שוואקי":"יעקב שוואקי","yakov yitzchok weingarten":"יעקב יצחק וויינגארטן","יעקב יצחק וויינגארטן":"יעקב יצחק וויינגארטן","yanki rothschild":"יענקי רוטשילד","יענקי רוטשילד":"יענקי רוטשילד","yechiel schron":"יחיאל שראן","יחיאל שראן":"יחיאל שראן","yehuda green":"יהודה גרין","יהודה גרין":"יהודה גרין","yermie damen":"ירמי דמן","ירמי דמן":"ירמי דמן","yiddish nachas":"אידיש נחת","אידיש נחת":"אידיש נחת","yidi bialostozky":"יודי ביאלוסטוצקי","יודי ביאלוסטוצקי":"יודי ביאלוסטוצקי","yissocher gutman":"יששכר גוטמאן","יששכר גוטמאן":"יששכר גוטמאן","yoel binyamin weiss":"יואל בנימין ווייס","יואל בנימין ווייס":"יואל בנימין ווייס","yoeli klein":"יואלי קליין","יואלי קליין":"יואלי קליין","yoely lebovits":"יואלי לעבאוויטש","יואלי לעבאוויטש":"יואלי לעבאוויטש","yonason schwartz":"יונתן שווארץ","יונתן שווארץ":"יונתן שווארץ","yoni z":"יוני זיגלבוים","יוני זיגלבוים":"יוני זיגלבוים","yosef zev braver":"יוסף זאב בראווער","יוסף זאב בראווער":"יוסף זאב בראווער","yossi desser":"יוסי דעססער","יוסי דעססער":"יוסי דעססער","zusha":"זושא","זושא":"זושא","nachman fuchs":"נחמן פוקס","נחמן פוקס":"נחמן פוקס","gershy schwarcz":"גערשי שווארץ","גערשי שווארץ":"גערשי שווארץ","yakov shlomo gross":"יעקב שלמה גראס","יעקב שלמה גראס":"יעקב שלמה גראס","hershel rosenberg":"הערשל ראזענבערג","הערשל ראזענבערג":"הערשל ראזענבערג","thank you hashem tyh":"טנקיו השם","טנקיו השם":"טנקיו השם","cheskie weisz":"משה יחזקי' ווייס","משה יחזקי ווייס":"משה יחזקי' ווייס","chaim mordche feuerwerker":"חיים מרדכי פייערווערגער","חיים מרדכי פייערווערגער":"חיים מרדכי פייערווערגער","mendy twerski":"מענדי טווערסקי","מענדי טווערסקי":"מענדי טווערסקי","yossi lauber":"יוסי לויבער","יוסי לויבער":"יוסי לויבער","yiddishe velt":"אידישע וועלט","אידישע וועלט":"אידישע וועלט","shmili landau":"שמילי לאנדא","שמילי לאנדא":"שמילי לאנדא","shmuel dovid landau":"שמואל דוד לאנדא","שמואל דוד לאנדא":"שמואל דוד לאנדא","gershy israeli":"גרשי ישראלי","גרשי ישראלי":"גרשי ישראלי","kalmey schwartz":"קלמי שווארץ","קלמי שווארץ":"קלמי שווארץ","dovid rotberg":"דוד רוטברג","דוד רוטברג":"דוד רוטברג","duvid schwarcz":"דוד שווארץ","דוד שווארץ":"דוד שווארץ","dj farbreng":"די ג'יי פארברענג","די ג יי פארברענג":"די ג'יי פארברענג","berel faiden":"בערל פיידן","בערל פיידן":"בערל פיידן","mordechai v landau":"מרדכי וואלף לאנדא","מרדכי וואלף לאנדא":"מרדכי וואלף לאנדא","hershy bleich":"הערשי בלייך","הערשי בלייך":"הערשי בלייך","thank you hashem":"טנקיו ה","טנקיו ה":"טנקיו ה","heedy rosenberg":"הידי רוזנברג","הידי רוזנברג":"הידי רוזנברג","lazer weinstock":"אליעזר וויינשטאק","אליעזר וויינשטאק":"אליעזר וויינשטאק","avrumy holczler":"אברמי האלצלער","אברמי האלצלער":"אברמי האלצלער","laybi daitsch":"לייבי דייטש","לייבי דייטש":"לייבי דייטש","shmaya klein":"שמעי' קליין","שמעי קליין":"שמעי' קליין","chananya rotenberg":"חנניה רוטנברג","חנניה רוטנברג":"חנניה רוטנברג","roimemu choir":"מקהלת רוממו","מקהלת רוממו":"מקהלת רוממו","akiva elbogen":"עקיבא עלבויגן","עקיבא עלבויגן":"עקיבא עלבויגן","tyh boys":"ילדי טנקיו ה","ילדי טנקיו ה":"ילדי טנקיו ה","mareches satmar":"מערכת סאטמאר","מערכת סאטמאר":"מערכת סאטמאר","sendy oppman":"סנדי אופמן","סנדי אופמן":"סנדי אופמן","nachman cohen":"נחמן כהן","נחמן כהן":"נחמן כהן","אברהם פריעד":"אברהם פריעד","זיינוויל וויינבערגער":"זיינוויל וויינבערגער","motti steinmetz":"מאטי שטיינמענץ","מאטי שטיינמענץ":"מאטי שטיינמענץ","mordechai werdyger":"מרדכי ווערדיגער","מרדכי ווערדיגער":"מרדכי ווערדיגער","ליפא שמעלצער":"ליפא שמעלצער","שלומי גערטנער":"שלומי גערטנער","avrumi kalish":"אברמי קאליש","אברמי קאליש":"אברמי קאליש","מיכאל שניצלער":"מיכאל שניצלער","שמואלי אונגאר":"שמואלי אונגאר","levy falkowitz meilech braunstein the shira":"לוי פאלקאוויטש","motti ilowitz":"מאטי אילאוויטש","ברוך לעווין":"ברוך לוין","די ג יי פאברענג":"די ג'יי פארברענג","די ג יי פאבענגען":"די ג'יי פארברענג","חיים גאלד":"חיים גולד","שלום לעמער":"שלום למר","יוסי פערל":"יוסי פרל","דוד ברגר":"דוד בערגער","שלומי גולדמן":"שלומי גאלדמאן","לוי djs":"לוי DJs","מאטי שטיינמעץ":"מאטי שטיינמענץ","הארמאניקא":"הרמוניקה","הארמוניקא":"הרמוניקה","דיג יי יהודה מור":"די ג'יי יהודה מור","אברומי קאליש":"אברמי קאליש","שולם למר":"שלום למר","אברומי סאמעט":"אברמי סאמעט","pirchei agudath israel":"פרחי אגודת ישראל","יואל יושע וייס":"יואל יושע ווייס","shmuel schapiro":"שמואל שפירו","מאיר נוסנצוויג":"מאיר נוסנצווייג","anshel friedman":"אנטשי פרידמאן","ushi landesman":"אושי לנדסמן","שמואל גריינימן":"שמואל גריינמן","שלומי שינפלד":"שלומי שיינפלד","shaye gross":"ישעי' גרוס","פינקי וועבער":"פינקי וועבר","yiftach dekel":"יפתח דקל","אברמי דערמער":"אברומי דערמער","אברומי רוזפלד":"אברומי רוזנפלד","אהרלה וינטרוב":"אהרל'ה וינטרוב","יואלי ברוין":"יואל ברוין","שרגי קלוגער":"שרגי קלוגר","מוקי סלומון":"מוקי סלמון","chaim dvash":"חיים דבש","חילי פוזן":"חילי פויזן","חסידימלעך":"חסידימ'לעך","ari kraus":"ארי קראוס","yehuda fleishman":"יהודה פליישמן","תלי בריל":"תלי ברילל","pesach eidenson":"פסח איידנסון","chaim mordechai eckstein":"חיים מרדכי עקשטיין","bentzion shenker":"בן ציון שנקר","יוסל׳ה קרישבסקי":"יוסל'ה קרישבסקי","ישעיה זאב טאבק":"ישעי זאב טאבאק","ר שמואל טולידאנו":"שמואל טולידאנו","motti rosenfeld":"מוטי רוזנפלד","דוד פדר":"דוד פעדער","yoeli freund":"יואלי פריינד","shabsi mordechai teichman":"שבתי מרדכי טייכמאן","mendi jerufi":"מנדי ג'רופי","מנדי ברנדווין":"מנדי ברנדויין"};
Object.assign(CANON,{"romemu choir":"מקהלת רוממו","roimemu":"מקהלת רוממו","malchus choir":"מקהלת מלכות","malchut choir":"מקהלת מלכות","shira choir":"מקהלת שירה","yedidim choir":"מקהלת ידידים","yedidim international choir":"מקהלת ידידים","miami boys choir":"מקהלת מיאמי","the miami boys choir":"מקהלת מיאמי","neshama choir":"מקהלת נשמה","kapella choir":"מקהלת קאפלה","kappella choir":"מקהלת קאפלה","shir vshevach boys choir":"שיר ושבח","shir v shevach boys choir":"שיר ושבח","shaya gross":"שייע גרוס","yeshaya gross":"שייע גרוס","shaye gross":"שייע גרוס","yoeli davidowitz":"יואלי דוידוביץ","yoeli davidovich":"יואלי דוידוביץ","elchanan steinmetz":"אלחנן שטיינמץ","suscher gutman":"יששכר גוטמאן","suscheer guttman":"יששכר גוטמאן","yisoscher guttman":"יששכר גוטמאן","kalmy schwartz":"קלמי שווארץ","tyh":"טנקיו ה","טנקיו השם":"טנקיו ה","thank you hashem tyh":"טנקיו ה","mordechai ben david":"מרדכי בן דוד","yerachmiel begun":"ירחמיאל ביגון","yoely klein":"יואלי קליין","shimmy levy":"שמעי לוי","david feder":"דוד פעדער"});
/* zing-artists-directory 2026-12-30: ALL 2597 artists from the owner's
   Zing, embedded gz+b64 and parsed lazily on first use (cold-isolate
   cost stays off the status path). Display name = canonical heName so
   EN/HE spellings land on ONE singer page; ambiguous aliases (same
   normalized name for two different singers) are dropped, never guessed. */
let _ARTDIR=null,_DIRALIAS=null,_DIRBYID=null,_DIRBYNAME=null;
function artistDir(){
 if(_ARTDIR)return _ARTDIR;
 let rows=[];
 try{const bin=Uint8Array.from(atob(ARTISTDIRGZ),c=>c.charCodeAt(0));
  /* synchronous gunzip is unavailable; rows are stored plain b64 JSON
     when small enough -- see build tail (gzip only if it shrinks). */
  rows=JSON.parse(new TextDecoder().decode(bin));}catch(e){rows=[];}
 _ARTDIR=rows.map(r=>({id:r[0],en:r[1],he:r[2],img:r[3],
  name:CANON[normA(r[2])]||CANON[normA(r[1])]||r[2]||r[1]}))
  .filter(a=>a.name&&a.name!=="YidMusic");
 _DIRALIAS=new Map();_DIRBYID=new Map();_DIRBYNAME=new Map();
 const ambiguous=new Set();
 for(const a of _ARTDIR){
  _DIRBYID.set(String(a.id),a);
  if(!_DIRBYNAME.has(normA(a.name)))_DIRBYNAME.set(normA(a.name),a);
  for(const n of [a.en,a.he,a.name]){
   const k=normA(n);if(!k||k.length<3)continue;
   const cur=_DIRALIAS.get(k);
   if(cur&&cur!==a.name)ambiguous.add(k);
   else _DIRALIAS.set(k,a.name);}}
 for(const k of ambiguous)_DIRALIAS.delete(k);
 return _ARTDIR;}
function dirAlias(name){artistDir();return _DIRALIAS.get(normA(name))||null;}
function dirAliasK(k){artistDir();return _DIRALIAS.get(k)||null;}
function dirImgUrl(a){return a&&a.img?"/api/artist-img/dir"+a.id+"?v=10":null;}
/* same singer parsing as app.html clean(), so server and phone agree */
/* Artist-primary (2026-12-30): one song, one singer page. Featured /
   choir / band / producer credits stay in artists[] as credit only;
   pages and counts group by artists[0] (the primary) alone. */
const CHANNEL_ARTIST=new Set(["musicblitz","musickval","music table",
 "jewish music insider","sys studios","elimarcusmusic","uh music",
 "meni music","nishma music","various artists","various","va",
 "אמנים שונים","official","music video"]);
const PRODUCER_RE=/\\b(productions?|studios?|records|media|channel|presents|entertainment|official)\\b|הפקות|אולפני|אולפן/i;
const ENSEMBLE_RE=/מקהלת|תזמורת|להקת|חבורת|\\b(choir|band|orchestra|ensemble)\\b/i;
function canonName(v){
 const raw=noLinks(String(v||"")).replace(/^(הרב|רבי|rabbi)\s+/i,"")
  .replace(/\s+official$/i,"").trim();
 if(!raw)return "";
 /* never strip Choir/Band/מקהלת off: "Shea Kaller Band" is the band,
    not Shea Kaller the singer; exact/EXTRA names merge EN-HE choirs */
 const tries=[raw,raw.replace(/^the\s+/i,""),
  "מקהלת "+raw,"להקת "+raw];
 for(const t of tries){const k=normA(t);
  const hit=CANON[k]||dirAliasK(k);
  /* directory maps "Shea Kaller Band" to the man: a band/choir credit
     must stay the band, never merge into the singer's page */
  if(hit&&!(ENSEMBLE_RE.test(raw)&&!ENSEMBLE_RE.test(hit)))return hit;}
 return raw;}
function knownPrefix(v){
 /* "Shea Berko Avrumy Berko Production" / "Yidi Bialostozky The Shira
    Choir Yanky Briskman Production": the singer is the known-name
    prefix; the rest is choir/producer credit, never the page. */
 const toks=String(v).split(/\s+/).filter(Boolean);
 if(toks.length<3)return null;
 const restAll=toks.slice(2).join(" ");
 if(!PRODUCER_RE.test(v)&&!ENSEMBLE_RE.test(restAll))return null;
 /* "Shea Kaller Band": remainder is only the ensemble word -- the
    band itself is the act, not the man plus credit */
 if(/^(the\s+)?(boys\s+)?(choir|band|orchestra)$/i.test(restAll))return null;
 for(let i=Math.min(4,toks.length-1);i>=2;i--){
  const k=normA(toks.slice(0,i).join(" "));
  const hit=CANON[k]||dirAliasK(k);
  if(hit)return hit;}
 if(PRODUCER_RE.test(v)&&toks.length>=5)return toks.slice(0,2).join(" ");
 return null;}
function splitCredits(v){
 let s=unesc(String(v||"")).replace(/_/g," ").replace(/🎬/g," ")
  .replace(/[\[(]\s*(?:feat\.?|ft\.?|featuring|בהשתתפות)\s+([^\])]+)[\])]/gi," feat. $1 ")
  .replace(/[\[(]\s*(?:feat\.?|ft\.?|featuring|בהשתתפות)\s+/gi," feat. ")
  .replace(/[\[(][^\])]*[\])]/g," ").replace(/[\[\]()]/g," ");
 const out=[];
 for(let part of s.split(/\s+(?:&|×|x|~|\+|feat\.?|ft\.?|featuring|בהשתתפות|בשיתוף|עם|and)\s+|\s*,\s*/i)){
  part=part.trim().replace(/^הרב\s+/,"");
  if(!part)continue;
  const pre=knownPrefix(part);
  if(pre){out.push(pre);continue;}
  if(part.includes(" - ")){
   /* EN-HE duplicate ("Shmuel - שמואל") or singer+choir: split and let
      canon+dedupe collapse the same singer spelled twice */
   for(const q of part.split(/\s+-\s+/)){
    const qq=q.trim();if(!qq||/^official$/i.test(qq))continue;
    const qp=knownPrefix(qq);out.push(qp||qq);}
   continue;}
  out.push(part);}
 return out;}
function creditClass(v){
 const k=normA(v);
 if(!k||k==="yidmusic"||CHANNEL_ARTIST.has(k))return 3;
 if(PRODUCER_RE.test(v)&&!CANON[k]&&!dirAliasK(k))return 2;
 if(ENSEMBLE_RE.test(v)||/^(dj|די ג)/i.test(v))return 1;
 return 0;}
function primaryOrder(arts){
 const seen=new Set(),uniq=[];
 for(const a of arts){const k=normA(a);
  if(!k||seen.has(k))continue;seen.add(k);uniq.push(a);}
 const real=uniq.filter(a=>creditClass(a)<3);
 const pool=real.length?real:uniq;
 /* stable: first real singer wins; ensemble/DJ only if no singer;
    producer/studio only if nothing else exists */
 return pool.map((a,i)=>[creditClass(a),i,a])
  .sort((m,n)=>m[0]-n[0]||m[1]-n[1]).map(r=>r[2]);}
function cleanArtists(x){
 let t=noLinks(String(x.title||"").replace(/🎧/g," ").replace(/📝.*$/s,"").replace(/Credit:.*$/s,""));
 let a="";
 const mm=String(x.text||"").match(/🎙\s*#?([^\s💿📀✍🎧]+(?:_[^\s💿📀✍🎧]+)*)/);
 if(t.includes("•")){const p=t.split("•");a=p.slice(1).join("•").trim();t=p[0].trim();}
 if(mm&&!a)a=mm[1].replace(/_/g," ");
 let raw=(x.artists&&x.artists.length?x.artists:[a||"YidMusic"]);
 /* swapped video: artist="Adios (Live) (Music Video)", title="🎬 Singer" */
 const rawJoined=raw.join(" ");
 if(/\(music video\)/i.test(rawJoined)&&/🎬/.test(String(x.title||"")))
  raw=[String(x.title).replace(/🎬/g," ").trim()];
 let arts=primaryOrder(raw.flatMap(splitCredits)
  .map(v=>canonName(v)).filter(Boolean));
 if(!arts.length||(arts.length===1&&creditClass(arts[0])===3)){
  /* channel/unknown artist: the singer is in the title. Known singer
     segment wins (first or last); else old Title - Singer heuristic
     only for a short name-like tail. */
  const segs=t.replace(/^(musicblitz|musickval|music table)\s*[-–]\s*/i,"")
   .split(/\s+[-–]\s+/).map(v=>v.trim()).filter(Boolean);
  let found=null;
  for(const seg of segs){
   const first=splitCredits(seg)[0];
   if(first&&(CANON[normA(first)]||dirAlias(first))){found=seg;break;}
   /* "MusicBlitz - Motty Steinmetz Nechdal": singer is the known
      name prefix of the segment, song title follows */
   const toks=seg.split(/\s+/);
   for(let i=Math.min(4,toks.length-1);i>=2&&!found;i--){
    const pre=toks.slice(0,i).join(" ");
    if(CANON[normA(pre)]||dirAlias(pre))found=pre;}}
  if(!found&&segs.length>1){
   const last=segs[segs.length-1];
   if(last.length>2&&last.length<45&&last.split(/\s+/).length<=4
     &&!/\d{4}|wedding|חתונה|live|remix|official|video/i.test(last))
    found=last;}
  if(found)arts=primaryOrder(splitCredits(found).map(canonName).filter(Boolean));}
 if(!arts.length||creditClass(arts[0])===3)arts=["YidMusic"];
 return arts;}
const isWedItem=x=>String(x.id).startsWith(SRC.wed+"/")||
 WED2RE.test(String(x.id))||x.wedding===true;/* owner upload bot: wedding: caption */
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
 const hue=(h%24)*47%360;
 const g=[`hsl(${hue},42%,18%)`,`hsl(${(hue+40)%360},45%,34%)`];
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
let _PH=new Map();
async function coverPNG(song,id){
 /* Distinct placeholder per song (2026-12-31: every placeholder was
    the identical grey disc -- 39% of catalog looked broken/mixed).
    Hue seeded by song id, 256px, cached per hue bucket. Still a
    placeholder, never another item's picture. */
 let h=0;const key=String(id||(song&&song.title)||"yidmusic");
 for(let i=0;i<key.length;i++)h=(Math.imul(h,31)+key.charCodeAt(i))>>>0;
 const bucket=h%24;if(_PH.has(bucket))return _PH.get(bucket);
 const hue=(bucket*47)%360;
 const hsl=(hh,ss,ll)=>{const c=(1-Math.abs(2*ll-1))*ss,x=c*(1-Math.abs(((hh/60)%2)-1)),m=ll-c/2;
  const[r,g,b]=hh<60?[c,x,0]:hh<120?[x,c,0]:hh<180?[0,c,x]:hh<240?[0,x,c]:hh<300?[x,0,c]:[c,0,x];
  return[Math.round((r+m)*255),Math.round((g+m)*255),Math.round((b+m)*255)];};
 const W=256,raw=new Uint8Array(W*(1+W*3));
 for(let y=0;y<W;y++){const o=y*(1+W*3);raw[o]=0;
  for(let x=0;x<W;x++){const t=(x+y)/(2*W),dx=x-128,dy=y-106,d2=dx*dx+dy*dy;
   const ring=(d2>54*54&&d2<68*68)?0.10:0;
   const disc=d2<54*54?0.06:0;
   const[r,g,b]=hsl(hue,0.42,0.16+0.20*t+ring+disc);
   raw[o+1+x*3]=r;raw[o+2+x*3]=g;raw[o+3+x*3]=b;}}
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
 _PH.set(bucket,out);return out;}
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
 /* Only a song's OWN cover may be cached immutable. A fallback picture
    (album/wedding/artist/related) cached immutable under this song's
    cover URL is exactly how a restored own cover stayed replaced for
    7 days in browser+edge (2026-12-30 cover audit): fallbacks get 1h. */
 const own=extra&&extra["x-cover-kind"]==="own";
 return new Response(buf,{headers:{"content-type":
   sniffImg(buf,f.headers.get("content-type")),
  "cache-control":own?"public,max-age=604800,immutable":"public,max-age=3600",
  ...(extra||{})}});}
function sourceCoverBlocked(song){
 /* Owner order 2026-12-30: every cover of every thing must stay and
    never be replaced by another picture. The 2026-12-29 block that
    lived here is what made wedding covers disappear (517 wedding-feed
    tracks served singer photos/placeholders instead of their own
    cover; 34 of 40 wedding groups showed an artist picture). Own
    covers are never blocked again. */
 return false;}
/* One cleaned title/artist for every client (2026-12-29 API audit):
   /api/songs used to send the RAW artist, so the app split singers the
   website had merged (CANON) and grouped albums by raw artist+album
   including album:null -- 984 "albums" titled null vs the website 215.
   Now the server sends the same cleaned title + canonical artists the
   website clean() produced, plus explicit album/wedding grouping. */
const _caMemo=new WeakMap();
function cleanTitleArtist(x){
 const _hit=_caMemo.get(x);if(_hit)return _hit;
 const arts=cleanArtists({title:cleanTitle(x.title),text:x.text,artists:x.artists});
 let t=noLinks(String(x.title||"").replace(/🎧/g," ").replace(/📝.*$/s,"").replace(/Credit:.*$/s,""));
 /* swapped video: real title was stored as the artist */
 if(/\(music video\)/i.test((x.artists||[]).join(" "))&&/🎬/.test(String(x.title||"")))
  t=noLinks((x.artists||[]).join(" ").replace(/\(music video\)/gi,""));
 /* channel name is never part of the title, and when the singer came
    out of the title ("MusicBlitz - Singer - Song") his segment goes too */
 const _chan=t.match(/^(musicblitz|musickval|music table)\s*[-–]\s*(.+)$/i);
 if(_chan){t=_chan[2].trim();
  const _segs=t.split(/\s+[-–]\s+/);
  if(_segs.length>1&&arts[0]&&arts[0]!=="YidMusic"){
   const _keep=_segs.filter(seg=>{
    const f=splitCredits(seg)[0];
    return !(f&&normA(canonName(f))===normA(arts[0]));});
   if(_keep.length&&_keep.length<_segs.length)
    t=_keep.join(" - ").split("|")[0].trim();}}
 if(t.includes("•"))t=t.split("•")[0].trim();
 if(!t||/^yidmusic$/i.test(t))
  t=(String(x.text||"").split("\\n").map(v=>noLinks(v))
     .find(v=>v&&v.length>2&&!/^yidmusic$/i.test(v))||"Song").slice(0,80);
 if(t.includes(" - ")&&arts[0]&&arts[0]!=="YidMusic"){
  const parts=t.split(" - ");
  const _isArt=seg=>{const f=splitCredits(seg)[0];
   return f&&normA(canonName(f))===normA(arts[0]);};
  if(parts.length>1&&_isArt(parts[parts.length-1]))
   t=parts.slice(0,-1).join(" - ").trim();
  else if(parts.length>1&&_isArt(parts[0])
    &&(x.artists||[]).some(v=>creditClass(canonName(v))===3))
   t=parts.slice(1).join(" - ").trim();}
 t=t.replace(/\s+/g," ").trim().slice(0,120);
 const _ca={title:t||"Song",artists:arts,artist:arts[0]};
 _caMemo.set(x,_ca);return _ca;}
const _cntYearFmt=new Intl.DateTimeFormat("en-US",
 {timeZone:"America/New_York",year:"numeric"});
const _yearCache=new Map();
const yearOf=x=>{if(!x.date)return"";
 const k=String(x.date).slice(0,10);let y=_yearCache.get(k);
 if(y===undefined){y=_cntYearFmt.format(new Date(x.date));
  if(_yearCache.size>4000)_yearCache.clear();_yearCache.set(k,y);}
 return y;};
/* Classification truth (2026-12-30 owner: a CD is a CD, a wedding is a
   wedding, everything else in its own place -- nothing false):
   - Album = a real named CD only: tracks carrying a real album name
     (compilations group by the CD name alone, not split per singer),
     or a non-wedding zip (a CD sent as one zip). Singer+year groups
     are Singles, NEVER albums (they inflated albums 118 -> 455).
   - A one-track album tag is a single until its CD mates arrive.
   - Wedding = wedding-feed items, wedding zips (dance-set titles),
     owner wedding uploads. Zip tracks never leak into singles. */
let _groupCache={list:null,len:-1,val:null};
function catalogGroups(list){
 if(_groupCache.list===list&&_groupCache.len===list.length&&_groupCache.val)
  return _groupCache.val;
 const _seenG=new Set();/* visibility audit 2026-12-30: duplicate index
   entries (same id) showed twice and inflated every count */
 const items=list.filter(x=>x&&x.id&&(x.video||x.file_id)&&!isBroken(x)&&!isLyrics(x)
   &&!String(x.id).startsWith(SRC.links+"/")
   &&!_seenG.has(x.id)&&_seenG.add(x.id));
 const alb=new Map(),wed=new Map(),caOf=new Map();
 for(const x of items){
  const ca=cleanTitleArtist(x);caOf.set(x.id,ca);
  const zipM=String(x.id).match(/^(.+\/\d+)-\d+$/);
  const wedSet=/\\b(1st|2nd|3rd|first|second|third) dance\\b|\\b(chuppah|chupa|meal|kumzitz|ballad set|pre[- ]?dance)\\b|חופה|קומזיץ/i.test(ca.title);
  if(isWedItem(x)||(zipM&&wedSet)){
   const rawK=wedKey(x,ca.artists);
   const k=rawK.startsWith("zip|")?"zip|"+tok(rawK):rawK;
   if(!wed.has(k))wed.set(k,{key:k,artist:ca.artist,
     day:String(x.date||"").slice(0,10),list:[],cap:""});
   const w=wed.get(k);w.list.push(x);
   if(!w.cap)w.cap=(cleanTextOf(x).split("\\n")[0]||"").slice(0,70);
   continue;}
  if(x.kind==="video")continue;
  const y=yearOf(x);
  let k=null,name=null;
  if(x.album&&noLinks(x.album)){name=noLinks(x.album);
   k="album|"+normA(name);}
  else if(zipM){const cap=(cleanTextOf(x).split("\\n")[0]||"").slice(0,70);
   name=(cap&&!/wedding|חתונה/i.test(cap))?cap:ca.artist+" Album";
   k="zipalbum|"+tok("zip|"+zipM[1]);}
  if(!k)continue;/* a single stays a single */
  if(!alb.has(k))alb.set(k,{key:k,real:true,name,
    artist:ca.artist,year:y?+y:null,list:[],recent:0,arts:new Map()});
  const a=alb.get(k);a.list.push(x);
  a.arts.set(ca.artist,(a.arts.get(ca.artist)||0)+1);
  a.recent=Math.max(a.recent,Date.parse(x.date)||0);}
 const albums=[...alb.values()].filter(a=>a.list.length>=2)
  .map(a=>{const top=[...a.arts.entries()].sort((m,n)=>n[1]-m[1]);
   a.artist=top.length>2&&top[0][1]<=a.list.length/2?"Various Artists":top[0][0];
   delete a.arts;return a;})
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
/* Cover resolver (owner order 2026-12-30, covers were mixed onto other
   items): a song cover is ONLY its own cover, else the cover of its
   own CD (same album group / same artist+album name), else the cover
   of its own wedding, else the neutral placeholder. NEVER the singer
   photo and NEVER another song's cover (the old artist/related/lead
   rungs put one item's picture on 834 other items). Singer pictures
   live only on artist surfaces (/api/artist-img, /api/artists).
   cover_kind in /api/songs tells clients which rung served. */

/* ===== Exhaustive kind/tag classification (2026-12-30) =====
   Every item gets ONE cls (album|single|wedding|video|sample) plus
   tags for every kind it truly is. Tags need strong evidence in the
   title/album/artist (never a stray word in a long caption).
   Tempo: audio-analyzed bpm/energy when present (x.bpm/x.energy from
   the analysis pipeline); otherwise only unmistakable kinds infer it
   (hora/dance/freilach = lively, kumzitz/ballad = slow). Unknown
   tempo stays unknown -- a slow mix must contain only slow songs,
   so unknown is never guessed into a pure mix. */
const TAG_DEFS=[
 ["dance",/\\b(hora|freilach|freylekh|dance|tanz|simcha dance)\\b|הורה|פריילעך|ריקוד|טאנץ/i],
 ["kumzitz",/kumzitz|קומזיץ/i],
 ["chizuk",/chizuk|חיזוק|strengthen|never give up|אל תירא|חזק ואמץ|אמונה|בטחון|emunah|bitachon|hashem is with|השם איתי/i],
 ["zemirot",/zemirot|zemiros|זמירות|shalom aleichem|שלום עליכם|מה ידידות|כל מקדש|יום שבתון/i],
 ["shabbos",/shabbos|shabbat|שבת/i],
 ["children",/children|kinder|ילדים|קינדער|tyh boys|boys choir|מקהלת ילדים/i],
 ["choir",/choir|מקהלה|מקהלת|choral/i],
 ["acapella",/a ?cap+ella|אקפלה|וואקאל/i],
 ["instrumental",/instrumental|אינסטרומענטל|violin cover|piano cover|no vocals/i],
 ["remix",/remix|רימיקס|\\bdj\\b|די ג'יי|upmix|mashup/i],
 ["live",/\(live\)|\\blive\\b|לייוו|בהופעה|קונצרט|concert/i],
 ["classic",/classic|oldies|golden old|קלאסיש|ישן נושן|vintage/i],
 ["nigun",/nigun|ניגון/i],
 ["medley",/medley|מחרוזת/i],
 ["cover",/\\bcover\\b|קאווער/i],
 ["chuppah",/chuppah|chupa|חופה/i],
 ["simcha",/simcha|שמחה|שמחת/i],
 ["chanukah",/chanukah|hanukkah|חנוכה/i],
 ["purim",/purim|פורים/i],
 ["pesach",/pesach|passover|פסח/i],
 ["sukkos",/sukkos|sukkot|סוכות/i],
 ["yomim-noraim",/selichos|selichot|סליחות|ימים נוראים|rosh hashana|ראש השנה|yom kippur|יום כיפור/i],
 ["ballad",/ballad|באלאד/i],
 ["wedding-song",/wedding|חתונה/i],
 ["sefardi",/sefardi|sephard|ספרדי|מזרחי|mizrachi/i],
 ["chassidish",/chassidish|chasidish|חסידיש|חסידי/i]];
const _clsMemo=new WeakMap();let _kindsCache={list:null,val:null};
function classify(x,groups,ca){
 const hit=_clsMemo.get(x);if(hit)return hit;
 ca=ca||cleanTitleArtist(x);
 const alb=groups?groups.albumOf.get(x.id):null;
 const wed=groups?groups.weddingOf.get(x.id):null;
 const title=ca.title||"";
 const hay=(title+" "+(x.album||"")+" "+ca.artists.join(" ")).toLowerCase();
 const tags=[];
 for(const[name,re]of TAG_DEFS)if(re.test(hay))tags.push(name);
 if(/[\u0590-\u05ff]/.test(title))tags.push("hebrew-yiddish");
 else if(/[a-z]/i.test(title))tags.push("english");
 const yr=yearOf(x)?+yearOf(x):null;
 if(yr&&yr<2016&&!tags.includes("classic"))tags.push("classic");
 /* tempo: analyzed first, strong-kind inference second, else unknown */
 let tempo=null,bpm=(typeof x.bpm==="number"&&x.bpm>30&&x.bpm<260)?Math.round(x.bpm):null;
 const energy=(typeof x.energy==="number")?x.energy:null;
 if(bpm)tempo=bpm<92?"slow":(bpm>=112?"lively":"mid");
 else if(x.tempo==="slow"||x.tempo==="lively"||x.tempo==="mid")tempo=x.tempo;
 else if(tags.includes("dance")||tags.includes("remix"))tempo="lively";
 else if(tags.includes("kumzitz")||tags.includes("ballad"))tempo="slow";
 if(tempo==="slow"&&!tags.includes("slow"))tags.push("slow");
 if(tempo==="lively"&&!tags.includes("lively"))tags.push("lively");
 const dateMs=Date.parse(x.date)||0;
 const isNew=!!dateMs&&(Date.now()-dateMs)<45*86400000
   &&(!x.added||(x.added-dateMs)<45*86400000);
 if(isNew)tags.push("new");
 let cls;
 if(wed||isWedItem(x))cls="wedding";
 else if(SAMPLE_RE.test(title))cls="sample";
 else if(x.kind==="video")cls="video";
 else if(alb)cls="album";
 else cls="single";
 if(cls==="video"||cls==="sample"){
  if(PROMO_RE.test(title)&&!tags.includes("promo"))tags.push("promo");
  if(x.duration&&(x.duration<35||x.duration>1800)
     &&!tags.includes("other"))tags.push("other");}
 const out={cls,tags,bpm,energy,tempo,is_new:isNew,
  tempo_source:bpm?"audio":(tempo?"kind":null)};
 _clsMemo.set(x,out);return out;}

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
 const _seenC=new Set();
 const items=list.filter(x=>(x.video||x.file_id)&&!isBroken(x)&&!isLyrics(x)
   &&!String(x.id).startsWith(SRC.links+"/")
   &&!_seenC.has(x.id)&&_seenC.add(x.id));
 const photo=new Map(),photoLoose=new Map(),albumOwn=new Map(),
  wedOwn=new Map(),realAlbumOwn=new Map();
 /* Stable pick (2026-12-30): first-in-list meant newest-first, so every
    newly added track with a cover silently replaced its album's,
    wedding's and singer's group cover. Oldest track (date, then id)
    wins forever; adding tracks can never change an existing cover. */
 const _older=(a,b)=>{const da=String(a.date||"9999"),db=String(b.date||"9999");
   return da<db||(da===db&&String(a.id)<String(b.id));};
 const keep=(map,k,x)=>{const cur=map.get(k);if(!cur||_older(x,cur))map.set(k,x);};
 for(const x of items){
  const ca=groups.caOf.get(x.id)||cleanTitleArtist(x);
  const pf=photoForName(x);
  if(pf)keep(photo,pf,x);
  if(pf&&ca.artists.length===1&&ca.artists[0]!=="YidMusic")
   keep(photo,ca.artists[0],x);
  else if(x.artist_img&&/^https:\/\//.test(x.artist_img)&&!pf)
   for(const a of ca.artists)
    if(a!=="YidMusic")keep(photoLoose,a,x);
  if(!ownCover(x))continue;
  const alb=groups.albumOf.get(x.id);
  if(alb)keep(albumOwn,alb.key,x);
  const wed=groups.weddingOf.get(x.id);
  if(wed)keep(wedOwn,wed.key,x);
  if(x.album)keep(realAlbumOwn,ca.artist+"|album|"+noLinks(x.album),x);}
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
  /* no singer-photo / other-song rung: placeholder instead */
  resolve.set(x.id,r||{kind:"placeholder",song:null});}
 const val={groups,photo,photoLoose,resolve};
 _coverCache={list,len:list.length,val};return val;}
function groupCoverInfo(list,all){
 const ci=all?coverIndex(all):null;
 /* oldest own-cover track wins forever (see coverIndex stable pick) */
 const oldest=arr=>arr.length?[...arr].sort((a,b)=>{
   const da=String(a.date||"9999"),db=String(b.date||"9999");
   return da<db?-1:da>db?1:(String(a.id)<String(b.id)?-1:1);})[0]:null;
 const pick=oldest(list.filter(x=>ownCover(x)))
   ||(ci?oldest(list.filter(x=>{const r=ci.resolve.get(x.id);
       return r&&(r.kind==="album"||r.kind==="wedding");})):null)
   ||oldest(list);/* else placeholder via that track's /api/cover */
 if(!pick)return{url:null,kind:"placeholder"};
 const r=ci?ci.resolve.get(pick.id):null;
 return{url:"/api/cover/"+tok(pick.id)+"?v=12",
  kind:r?r.kind:(ownCover(pick)?"own":"placeholder")};}
function groupCover(list,all){return groupCoverInfo(list,all).url;}
let _countsMemo={list:null,val:null};
function realCounts(list){
 if(_countsMemo.list===list&&_countsMemo.val)return _countsMemo.val;
 const _seenN=new Set();
 const items=list.filter(x=>(x.video||x.file_id)&&!isBroken(x)&&!isLyrics(x)&&!String(x.id).startsWith(SRC.links+"/")&&!_seenN.has(x.id)&&_seenN.add(x.id));
 let songs=0,videos=0,otherVideos=0,weddingTracks=0;
 const wed=new Set(),artists=new Set(),alb=new Map();
 for(const x of items){
  const arts=cleanTitleArtist(x).artists;
  if(arts[0]&&arts[0]!=="YidMusic")artists.add(normA(arts[0]));
  if(isWedItem(x)){weddingTracks++;wed.add(wedKey(x,arts));continue;}
  if(x.kind==="video"){
   if(arts[0]!=="YidMusic"&&isMusicVideoItem(x,cleanTitle(x.title)))videos++;
   else otherVideos++;
   continue;}
  songs++;
  const zipM=String(x.id).match(/^(.+\/\d+)-\d+$/);
  if(x.album&&noLinks(x.album)){const k="album|"+normA(noLinks(x.album));alb.set(k,(alb.get(k)||0)+1);}
  else if(zipM){const k="zipalbum|"+zipM[1];alb.set(k,(alb.get(k)||0)+1);}}
 /* every directory artist counts, even with no songs yet, so the
    status artist number equals the /api/artists list length */
 for(const a of artistDir())artists.add(normA(a.name));
 let albums=0,albumTracks=0;for(const [k,n] of alb)if(n>=2){albums++;albumTracks+=n;}
 const out={total:items.length,playable:items.length,songs,videos,otherVideos,
  weddings:wed.size,weddingTracks,albums,albumTracks,
  singles:songs-albumTracks,artists:artists.size,
  newest:items.reduce((m,x)=>(x.date&&(!m||x.date>m)?x.date:m),null)};
 _countsMemo={list,val:out};return out;}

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

/* ---------- additions backend (2026-12-30, owner-approved lists) ----------
   Shared playlists, follow validation, derived notifications, radio,
   mood/daily mixes, real play-count charts (batched client play events,
   never a pin per play), kids marking + enforcement, comments/likes,
   wedding planner, family profiles, stats, catalog delta, playlist
   import, clip validation, premium prepare-only (no charging, no prices).
   Tok ids only in every response; no source/channel/file_id ever leaves.
   Storage: __auth__ subcollections (playlists/charts/songLikes) and
   per-user fields, all merged in rebaseDiff; no KV, no D1. */
const byDateG=(a,b)=>((Date.parse(b.date)||0)-(Date.parse(a.date)||0))||(((b.msg_id||+String(b.id).split("/").pop()||0))-((a.msg_id||+String(a.id).split("/").pop()||0)));
const isTokId=s=>/^s[0-9a-f]{16}$/.test(String(s||""));
const clampInt=(v,lo,hi,d)=>{const n=Math.floor(+v);return Number.isFinite(n)?Math.min(hi,Math.max(lo,n)):(d==null?lo:d);};
function hashStr(s){let h=0x811c9dc5;const t=String(s);for(let i=0;i<t.length;i++){h^=t.charCodeAt(i);h=Math.imul(h,0x01000193);}return h>>>0;}
let _tokMapCache={list:null,map:null};
function tokMapOf(list){if(_tokMapCache.list!==list)_tokMapCache={list,map:new Map((list||[]).map(x=>[tok(x.id),x]))};return _tokMapCache.map;}
const playableItem=x=>!!x&&(x.video||x.file_id)&&!isBroken(x)&&!isLyrics(x)&&!String(x.id).startsWith(SRC.links+"/");
function caOfSong(groups,x){return (groups&&groups.caOf.get(x.id))||cleanTitleArtist(x);}
function isKidsItem(x,ca,auth){
 if(!x)return false;
 if(x.kids===1||x.kids===true)return true;
 const allow=((auth&&auth.settings)||{}).kidsArtists||[];
 if(!allow.length)return false;
 const arts=(ca&&ca.artists)||cleanTitleArtist(x).artists;
 return arts.length&&allow.includes(arts[0]);}
function profilesOf(user){
 const stored=Array.isArray(user&&user.profiles)?user.profiles:[];
 const out=stored.map(p=>({id:p.id,name:p.name||"Profile",kind:p.kind==="kid"?"kid":"parent",color:p.color||null,created:p.created||null}));
 if(!out.some(p=>p.id==="default"))
  out.unshift({id:"default",name:(user&&user.name)||"Me",kind:"parent",color:null,created:(user&&user.created)||null});
 return out.slice(0,6);}
function profileOf(user,pid){return profilesOf(user).find(p=>p.id===pid)||profilesOf(user)[0];}
const pidOf=me=>(me&&me.pid)||"default";
function kidsOn(me){
 if(!me||!me.user)return false;
 if(me.kidsClaim)return true;
 if(profileOf(me.user,pidOf(me)).kind==="kid")return true;
 return !!me.user.kidsMode;}
function dataOf(user,pid){
 if(!user)return {};
 if(pid&&pid!=="default")return (user.dataByProfile&&user.dataByProfile[pid])||{};
 return user.data||{};}
function setDataOf(user,pid,data){
 if(pid&&pid!=="default"){user.dataByProfile=user.dataByProfile||{};user.dataByProfile[pid]=data;}
 else user.data=data;}
function dataRevOf(user,pid){
 const m=user&&user.dataRevByProfile;
 if(m&&typeof m[pid||"default"]==="number")return m[pid||"default"];
 return (user&&user.dataRev)||0;}
function bumpDataRev(user,pid){
 user.dataRevByProfile=user.dataRevByProfile||{};
 const k=pid||"default";
 user.dataRevByProfile[k]=(user.dataRevByProfile[k]||((k==="default"&&user.dataRev)||0))+1;
 if(k==="default")user.dataRev=user.dataRevByProfile[k];
 return user.dataRevByProfile[k];}
function notifOf(user,pid){
 const by=user&&user.notifByProfile;
 const n=(by&&by[pid||"default"])||((!pid||pid==="default")?(user&&user.notif):null)||{};
 return{seenAt:n.seenAt||((user&&user.created)||0),
  readKeys:Array.isArray(n.readKeys)?n.readKeys:[],
  prefs:Object.assign({albums:true,followed:true,weddings:true,playlistShares:false},n.prefs||{})};}
function setNotifOf(user,pid,n){
 user.notifByProfile=user.notifByProfile||{};
 user.notifByProfile[pid||"default"]=n;
 if(!pid||pid==="default")user.notif=n;}
const FEATURES_DEFAULT={sharedPlaylists:"free",radio:"free",mixes:"free",charts:"free",
 kidsMode:"free",comments:"free",weddingPlanner:"free",familyProfiles:"free",
 stats:"free",smartDownloads:"free",androidAuto:"free",offline:"free",highQuality:"free"};
function featuresOf(auth){
 return Object.assign({},FEATURES_DEFAULT,((auth&&auth.settings)||{}).features||{});}
/* Premium prepare-only: plan tier + feature map exist, but until the
   owner turns premium on (settings.premiumEnabled, admin only) every
   feature is free for everyone. No prices, no charging anywhere. */
function canUse(auth,user,feature){
 const st=(auth&&auth.settings)||{};
 if(!st.premiumEnabled)return true;
 if(featuresOf(auth)[feature]!=="premium")return true;
 return !!user&&user.plan&&user.plan.tier==="premium";}
function planOf(auth,user){
 return{plan:{tier:(user&&user.plan&&user.plan.tier)||"free"},
  features:featuresOf(auth),
  premium:{available:!!((auth&&auth.settings)||{}).premiumEnabled,
   note:"Coming later. Nothing to pay now, and nothing changes in your app today."}};}
const _artistSetCache=new WeakMap();
function artistSetOf(raw,groups){
 let s=_artistSetCache.get(raw);
 if(s)return s;
 s=new Set();
 for(const x of raw||[]){if(!playableItem(x))continue;
  const a=caOfSong(groups,x).artist;if(a&&a!=="YidMusic")s.add(a);}
 _artistSetCache.set(raw,s);
 return s;}
function canonicalArtist(name,artistSet){
 const raw=String(name||"").trim().slice(0,80);if(!raw)return null;
 const canon=CANON[normA(raw)]||raw;
 if(artistSet&&artistSet.size&&!artistSet.has(canon))return null;
 return canon;}
function sanitizePlaylists(v){
 if(!Array.isArray(v))return null;
 return v.slice(0,100).map(p=>{
  if(!p||typeof p!=="object")return null;
  const ids=Array.isArray(p.ids)?p.ids.filter(isTokId).slice(0,500):[];
  return{id:String(p.id||("pl"+Math.random().toString(36).slice(2,10))).slice(0,40),
   name:noLinks(String(p.name||"Playlist")).slice(0,80)||"Playlist",ids,
   created:+p.created||null,updated:+p.updated||null,
   rev:clampInt(p.rev,1,1000000000,1),
   sharedId:(p.sharedId||p.shareId)?String(p.sharedId||p.shareId).slice(0,40):undefined,
   shareId:(p.shareId||p.sharedId)?String(p.shareId||p.sharedId).slice(0,40):undefined,
   showName:p.showName?true:undefined,
   sharedFrom:p.sharedFrom?String(p.sharedFrom).slice(0,40):undefined};}).filter(Boolean);}
function sanitizeStats(v){
 if(!v||typeof v!=="object"||Array.isArray(v))return null;
 const songsIn=(v.songs&&typeof v.songs==="object")?v.songs:{};
 let entries=Object.entries(songsIn).filter(([id])=>isTokId(id)).map(([id,s])=>{
  s=(s&&typeof s==="object")?s:{};
  const m={};
  if(s.m&&typeof s.m==="object")for(const[ym,c]of Object.entries(s.m).slice(0,24))
   if(/^\\d{4}-\\d{2}$/.test(ym)&&c&&typeof c==="object")
    m[ym]={p:clampInt(c.p,0,100000,0),s:clampInt(c.s,0,100000000,0)};
  return[id,{p:clampInt(s.p,0,100000,0),s:clampInt(s.s,0,100000000,0),
   last:clampInt(s.last,0,4102444800000,0)||null,m}];});
 entries.sort((a,b)=>b[1].p-a[1].p||b[1].s-a[1].s);
 entries=entries.slice(0,500);
 const songs={};for(const[id,s]of entries)songs[id]=s;
 return{songs,totalSec:clampInt(v.totalSec,0,1000000000,0),
  since:clampInt(v.since,0,4102444800000,0)||null,
  days:Array.isArray(v.days)?[...new Set(v.days.filter(d=>/^\\d{4}-\\d{2}-\\d{2}$/.test(String(d))))].slice(0,732):[]};}
const DATA_KEYS=["liked","disliked","history","recent","playlists","followed","savedLib",
 "notInterested","settings","comments","stats","downloads","weddingPlanner","extra"];
/* data.extra is where the app keeps the parent PIN hash, profiles,
   wedding plans, saved albums/weddings, EQ, notification reads.
   It was dropped as an unknown key, so the PIN and all of that
   vanished on sign-out/in (2027-01-01). Persist a bounded copy. */
const EXTRA_KEYS=["profiles","activeProfile","profileData","weddingPlans",
 "stats","notifRead","notifSeenAt","sharedWithMe","artistAlerts",
 "commentLikes","premiumNotify","kidsOn","kidsPinHash","savedAlbums",
 "savedWeddings","parentPinHash","smartQueue","dlOrigin","eq"];
function sanitizeExtra(v){
 if(!v||typeof v!=="object"||Array.isArray(v))return null;
 const out={};
 for(const k of EXTRA_KEYS){
  if(v[k]===undefined)continue;
  const val=v[k];
  if(k==="kidsPinHash"||k==="parentPinHash"){
   if(/^[0-9a-f]{64}$/.test(String(val||"")))out[k]=String(val);
   else if(val==="")out[k]="";
   continue;}
  if(k==="kidsOn"||k==="premiumNotify"){out[k]=!!val;continue;}
  if(k==="activeProfile"){out[k]=String(val||"").slice(0,40);continue;}
  if(k==="notifSeenAt"){out[k]=clampInt(val,0,4102444800000,0);continue;}
  try{
   const str=JSON.stringify(val);
   if(str&&str.length<=60000)out[k]=JSON.parse(str);
  }catch(e){}}
 return JSON.stringify(out).length<=150000?out:null;}
function sanitizeSettings(v){
 if(!v||typeof v!=="object"||Array.isArray(v))return null;
 const out={};
 for(const[k,val]of Object.entries(v).slice(0,80)){
  if(!/^[a-zA-Z][a-zA-Z0-9_]{0,40}$/.test(k))continue;
  if(typeof val==="boolean"||typeof val==="number")out[k]=val;
  else if(typeof val==="string")out[k]=val.slice(0,200);
  else if(Array.isArray(val))
   out[k]=val.slice(0,200).map(x=>String(x).slice(0,80));}
 /* theme/quality/carAuto etc. ride here; keep them exactly */
 return out;}
function sanitizeDataPatch(patch,raw,groups){
 const clean={},dropped={},unknown=[];
 let playEvents=null,playBatchId=null,wedding=null;
 const tokArr=(v,cap)=>Array.isArray(v)?[...new Set(v.filter(isTokId))].slice(0,cap):null;
 for(const key of Object.keys(patch||{})){
  const v=patch[key];
  if(key==="playEvents"||key==="playBatchId")continue;
  if(!DATA_KEYS.includes(key)){unknown.push(key);continue;}
  if(key==="liked"||key==="disliked"||key==="savedLib"||key==="notInterested"||key==="downloads"){
   const a=tokArr(v,5000);if(a)clean[key]=a;else dropped[key]="not a list";continue;}
  if(key==="history"||key==="recent"){
   const a=Array.isArray(v)?v.filter(isTokId).slice(0,500):null;
   if(a)clean[key]=a;else dropped[key]="not a list";continue;}
  if(key==="playlists"){const a=sanitizePlaylists(v);
   if(a)clean[key]=a;else dropped[key]="not a list";continue;}
  if(key==="followed"){
   if(!Array.isArray(v)){dropped[key]="not a list";continue;}
   const set=artistSetOf(raw,groups),ok=[],bad=[];
   for(const n of v.slice(0,400)){const c=canonicalArtist(n,set);
    if(c){if(!ok.includes(c))ok.push(c);}else bad.push(String(n).slice(0,80));}
   clean[key]=ok.slice(0,200);
   if(bad.length)dropped.followedUnknown=bad.slice(0,50);
   continue;}
  if(key==="settings"){const a=sanitizeSettings(v);
   if(a)clean[key]=a;else dropped[key]="bad settings";continue;}
  if(key==="extra"){const a=sanitizeExtra(v);
   if(a)clean[key]=a;else dropped[key]="bad extra";continue;}
  if(key==="comments"){
   if(v&&typeof v==="object"&&JSON.stringify(v).length<=50000)clean[key]=v;
   else dropped[key]="bad comments";continue;}
  if(key==="stats"){
   if(v&&typeof v==="object"&&Array.isArray(v.pendingPlays)){
    playEvents=v.pendingPlays.slice(0,500);
    playBatchId=v.batchId?String(v.batchId).slice(0,80):null;}
   const a=sanitizeStats(v);
   if(a)clean[key]=a;else dropped[key]="bad stats";continue;}
  if(key==="weddingPlanner"){wedding=v;continue;}}
 if(Array.isArray(patch&&patch.playEvents)){
  playEvents=patch.playEvents.slice(0,500);
  playBatchId=patch.playBatchId?String(patch.playBatchId).slice(0,80):playBatchId;}
 if(unknown.length)dropped.unknownKeys=unknown.slice(0,20);
 return{clean,dropped,playEvents,playBatchId,wedding};}
/* Aggregate batched play events into auth.charts. Idempotent per
   batchId per user (retry-safe). Counts are real reported plays only;
   they start when clients start sending batches. */
function applyPlayEvents(auth,user,events,batchId,raw){
 if(!Array.isArray(events)||!events.length)return{counted:0,duplicate:false};
 if(batchId){
  user.playBatches=Array.isArray(user.playBatches)?user.playBatches:[];
  if(user.playBatches.includes(batchId))return{counted:0,duplicate:true};
  user.playBatches.push(batchId);user.playBatches=user.playBatches.slice(-30);}
 auth.charts=(auth.charts&&typeof auth.charts==="object")?auth.charts:{};
 const byTok=tokMapOf(raw),now=Date.now();let counted=0;
 for(const ev of events.slice(0,500)){
  if(!ev||!isTokId(ev.id))continue;
  const song=byTok.get(ev.id);if(!song||!playableItem(song))continue;
  const p=clampInt(ev.p,1,20,1),s=clampInt(ev.s,0,86400,0);
  let at=+ev.at||now;if(at<now-30*86400000||at>now+86400000)at=now;
  const d=new Date(at),day=d.toISOString().slice(0,10),ym=day.slice(0,7);
  const c=auth.charts[ev.id]||{p:0,s:0,last:0,m:{},d:{}};
  c.p+=p;c.s+=s;c.last=Math.max(c.last||0,at);
  c.m=c.m||{};c.d=c.d||{};
  c.m[ym]=(c.m[ym]||0)+p;c.d[day]=(c.d[day]||0)+p;
  for(const k of Object.keys(c.d))if(k<new Date(now-40*86400000).toISOString().slice(0,10))delete c.d[k];
  for(const k of Object.keys(c.m))if(k<new Date(now-400*86400000).toISOString().slice(0,7))delete c.m[k];
  auth.charts[ev.id]=c;counted+=p;}
 const keys=Object.keys(auth.charts);
 if(keys.length>10000){
  keys.sort((a,b)=>(auth.charts[b].p||0)-(auth.charts[a].p||0));
  for(const k of keys.slice(10000))delete auth.charts[k];}
 return{counted,duplicate:false};}
const WEDDING_PARTS=[["kabbalas-panim","Kabbalas Panim"],["chuppah","Chuppah"],
 ["first-dance","First Dance"],["meal","Meal"],["second-dance","Second Dance"],
 ["bentching","Bentching"]];
function emptyWedding(){return{title:"",date:null,rev:0,updated:null,
 parts:WEDDING_PARTS.map(([key,name])=>({key,name,ids:[],count:0,ready:false}))};}
function sanitizeWedding(v,raw){
 if(!v||typeof v!=="object")return null;
 const byTok=raw?tokMapOf(raw):null;
 const inParts=Array.isArray(v.parts)?v.parts:[];
 const parts=WEDDING_PARTS.map(([key,name])=>{
  const p=inParts.find(x=>x&&x.key===key)||{};
  let ids=Array.isArray(p.ids)?[...new Set(p.ids.filter(isTokId))].slice(0,200):[];
  if(byTok)ids=ids.filter(id=>{const s=byTok.get(id);return s&&playableItem(s);});
  return{key,name,ids,count:ids.length,ready:ids.length>0};});
 return{title:noLinks(String(v.title||"")).slice(0,100),
  date:/^\\d{4}-\\d{2}-\\d{2}$/.test(String(v.date||""))?v.date:null,
  parts,readyParts:parts.filter(p=>p.ready).length,totalParts:6};}
function weddingOf(user,pid){
 const by=user&&user.weddingByProfile;
 const w=(by&&by[pid||"default"])||((!pid||pid==="default")?(user&&user.weddingPlanner):null);
 if(!w)return emptyWedding();
 const s=sanitizeWedding(w,null);
 s.rev=w.rev||0;s.updated=w.updated||null;return s;}
function setWeddingOf(user,pid,w){
 user.weddingByProfile=user.weddingByProfile||{};
 user.weddingByProfile[pid||"default"]=w;
 if(!pid||pid==="default")user.weddingPlanner=w;}
function slimSongOut(x,groups,raw){
 const ca=caOfSong(groups,x);
 const alb=groups?groups.albumOf.get(x.id):null,wed=groups?groups.weddingOf.get(x.id):null;
 const cl=classify(x,groups,ca);
 return{id:tok(x.id),title:ca.title,artist:ca.artist,artists:ca.artists,
  cls:cl.cls,tags:cl.tags,bpm:cl.bpm,tempo:cl.tempo,is_new:cl.is_new,
  kind:x.kind||"audio",date:x.date||null,added:x.added||null,duration:x.duration||null,
  year:yearOf(x)?+yearOf(x):null,album:x.album?noLinks(x.album):null,
  album_key:alb?alb.key:null,album_name:alb?alb.name:null,
  is_wedding:!!wed,wedding_key:wed?wed.key:null,wedding_name:wed?wed.name:null,
  kids:!!(x.kids===1||x.kids===true),cover:"/api/cover/"+tok(x.id)+"?v=12"};}
const _catItemsCache=new WeakMap();
function catalogItems(raw,auth,me){
 const groups=catalogGroups(raw),kids=kidsOn(me);
 /* Memoized per index array (1102): radio/mixes/search/charts/
    notifications/presence rebuilt this 6.5k list per request.
    Callers must treat items as read-only (they filter/map copies). */
 const key=kids?"kids|"+(((auth&&auth.settings)||{}).kidsArtists||[]).join("|"):"all";
 let byKey=_catItemsCache.get(raw);
 if(byKey&&byKey.has(key))return{groups,items:byKey.get(key)};
 const items=[],_seenI=new Set();
 for(const x of raw||[]){
  if(!playableItem(x)||_seenI.has(x.id))continue;_seenI.add(x.id);
  const ca=caOfSong(groups,x);
  if(kids&&!isKidsItem(x,ca,auth))continue;
  items.push({x,ca,id:tok(x.id)});}
 if(!byKey){byKey=new Map();_catItemsCache.set(raw,byKey);}
 if(byKey.size>4)byKey.clear();
 byKey.set(key,items);
 return{groups,items};}
/* What a Kids session may see of the account data: kids songs only,
   no settings, no PIN hash (a 4-digit hash is brute-forceable), no
   parent profiles/plans/comments. */
function kidsDataView(data,raw,auth,me){
 const{items}=catalogItems(raw,auth,me);
 const ok=new Set(items.map(it=>it.id));
 const filt=a=>Array.isArray(a)?a.filter(id=>ok.has(id)):[];
 const out={...data};
 for(const k of["liked","disliked","history","recent","savedLib",
     "notInterested","downloads"])out[k]=filt(data[k]);
 out.playlists=(Array.isArray(data.playlists)?data.playlists:[])
  .map(pl=>({...pl,ids:filt(pl.ids)}));
 delete out.settings;delete out.comments;delete out.stats;
 const _kidArtists=new Set(items.map(it=>it.ca.artist));
 out.followed=(Array.isArray(data.followed)?data.followed:[])
  .filter(a=>_kidArtists.has(a));
 if(data.extra){const ex={...data.extra};
  delete ex.kidsPinHash;delete ex.parentPinHash;
  delete ex.profiles;delete ex.profileData;delete ex.weddingPlans;
  delete ex.sharedWithMe;delete ex.savedAlbums;delete ex.savedWeddings;
  delete ex.stats;delete ex.notifRead;delete ex.notifSeenAt;
  delete ex.artistAlerts;delete ex.commentLikes;delete ex.smartQueue;
  out.extra=ex;}
 return out;}
function spaceArtists(scored,limit,seedArtist){
 const out=[],counts=new Map();let lastArtist=null,run=0;
 const pool=[...scored];
 while(out.length<limit&&pool.length){
  let idx=pool.findIndex(it=>{
   const a=it.ca.artist;
   if(a===lastArtist&&run>=2)return false;
   if(seedArtist&&a===seedArtist&&(counts.get(a)||0)>=Math.ceil(limit*0.4))return false;
   return true;});
  if(idx<0)idx=0;
  const[it]=pool.splice(idx,1);
  out.push(it);
  if(it.ca.artist===lastArtist)run++;else{lastArtist=it.ca.artist;run=1;}
  counts.set(it.ca.artist,(counts.get(it.ca.artist)||0)+1);}
 return out;}
/* Pure mixes (2026-12-30): a mix contains ONLY its kind, by the
   classifier tags/tempo -- never by a keyword in a caption. Slow =
   tempo slow only; lively = tempo lively only; unknown tempo is in
   neither. Legacy ids keep working with honest meanings. */
const MOOD_MIXES=[
 {id:"slow",name:"Slow",tags:["slow"]},
 {id:"lively",name:"Lively",tags:["lively"]},
 {id:"dance",name:"Dance",tags:["dance"]},
 {id:"kumzitz",name:"Kumzitz",tags:["kumzitz"]},
 {id:"chizuk",name:"Chizuk",tags:["chizuk"]},
 {id:"children",name:"Children",tags:["children"]},
 {id:"choir",name:"Choir",tags:["choir"]},
 {id:"acapella",name:"Acapella",tags:["acapella"]},
 {id:"instrumental",name:"Instrumental",tags:["instrumental"]},
 {id:"remix",name:"Remix",tags:["remix"]},
 {id:"live",name:"Live",tags:["live"]},
 {id:"classic",name:"Classic",tags:["classic"]},
 {id:"new",name:"New",tags:["new"]},
 {id:"relax",name:"Relax",tags:["slow"]},
 {id:"happy",name:"Happy",tags:["lively"]},
 {id:"workout",name:"Workout",tags:["lively"],minBpm:112},
 {id:"focus",name:"Focus",tags:["instrumental","slow"],any:true},
 {id:"late-night",name:"Late Night",tags:["slow","kumzitz"],any:true},
 {id:"wedding",name:"Wedding",cls:"wedding"}];
function mixItems(mixId,raw,auth,me,limit){
 const{groups,items}=catalogItems(raw,auth,me);
 const data=dataOf(me.user,pidOf(me));
 const liked=new Set(Array.isArray(data.liked)?data.liked:[]);
 const followed=new Set(Array.isArray(data.followed)?data.followed:[]);
 const history=new Set(Array.isArray(data.history)?data.history:[]);
 const disliked=new Set([...(data.disliked||[]),...(data.notInterested||[])]);
 const day=new Date().toISOString().slice(0,10);
 let pool=items.filter(it=>!disliked.has(it.id));
 const clOf=it=>classify(it.x,groups,it.ca);
 if(mixId==="daily"){
  pool=pool.filter(it=>{const c=clOf(it).cls;return c==="single"||c==="album";});
  const histArtists=new Set();
  const byTok=tokMapOf(raw);
  for(const id of[...history].slice(0,100)){const s=byTok.get(id);
   if(s)for(const a of caOfSong(groups,s).artists)histArtists.add(a);}
  pool=pool.map(it=>{let score=hashStr(day+"|daily|"+it.id)%100/10;
   if(liked.has(it.id))score+=40;
   if(it.ca.artists.some(a=>followed.has(a)))score+=30;
   if(it.ca.artists.some(a=>histArtists.has(a)))score+=20;
   if(history.has(it.id))score-=15;
   if(it.x.added&&Date.now()-it.x.added<30*86400000)score+=5;
   return{...it,score};}).sort((a,b)=>b.score-a.score);
  return spaceArtists(pool,limit,null);}
 const mix=MOOD_MIXES.find(m=>m.id===mixId);
 if(!mix)return null;
 pool=pool.filter(it=>{
  const cl=clOf(it);
  if(mix.cls)return cl.cls===mix.cls;
  if(cl.cls==="video"||cl.cls==="sample")return false;
  if(mix.minBpm&&!(cl.bpm>=mix.minBpm||cl.tags.includes("dance")))return false;
  return mix.any?mix.tags.some(t=>cl.tags.includes(t))
                 :mix.tags.every(t=>cl.tags.includes(t));})
  .map(it=>{let score=hashStr(day+"|"+mixId+"|"+it.id)%100/10;
   if(liked.has(it.id))score+=15;
   if(it.ca.artists.some(a=>followed.has(a)))score+=10;
   return{...it,score};}).sort((a,b)=>b.score-a.score);
 return spaceArtists(pool,limit,null);}
function notificationsFor(raw,auth,me,limit){
 const pid=pidOf(me),notif=notifOf(me.user,pid),prefs=notif.prefs;
 const{groups,items}=catalogItems(raw,auth,me);
 const now=Date.now(),windowStart=now-30*86400000;
 const fresh=x=>x.added&&x.added>=windowStart&&
  !(x.date&&Date.parse(x.date)<x.added-365*86400000);
 const itemsByReal=new Map(items.map(it=>[it.x.id,it]));
 const out=[];
 if(prefs.albums)for(const g of groups.albums){
  const songs=g.list.filter(x=>itemsByReal.has(x.id)&&fresh(x));
  if(!songs.length)continue;
  const at=Math.max(...songs.map(x=>x.added));
  out.push({key:"album:"+g.key+":"+new Date(at).toISOString().slice(0,10),
   type:"album",at,title:g.name,artist:g.artist,album_key:g.key,
   cover:groupCoverInfo(g.list,raw).url,count:songs.length,
   song_ids:[...songs].sort(byDateG).slice(0,50).map(x=>tok(x.id))});}
 if(prefs.weddings)for(const g of groups.weddings){
  const songs=g.list.filter(x=>itemsByReal.has(x.id)&&fresh(x));
  if(!songs.length)continue;
  const at=Math.max(...songs.map(x=>x.added));
  out.push({key:"wedding:"+g.key+":"+new Date(at).toISOString().slice(0,10),
   type:"wedding",at,title:g.name,artist:g.artist,wedding_key:g.key,
   cover:groupCoverInfo(g.list,raw).url,count:songs.length,
   song_ids:[...songs].sort(byDateG).slice(0,50).map(x=>tok(x.id))});}
 if(prefs.followed){
  const followed=new Set(dataOf(me.user,pid).followed||[]);
  const byKey=new Map();
  for(const it of items){
   if(!fresh(it.x))continue;
   for(const a of it.ca.artists){
    if(!followed.has(a))continue;
    const day=new Date(it.x.added).toISOString().slice(0,10);
    const key="singer:"+a+":"+day;
    if(!byKey.has(key))byKey.set(key,{key,type:"singer",at:0,artist:a,
     title:"New from "+a,cover:"/api/cover/"+it.id+"?v=12",songs:[]});
    const g=byKey.get(key);g.at=Math.max(g.at,it.x.added);g.songs.push(it);}}
  for(const g of byKey.values())
   out.push({key:g.key,type:g.type,at:g.at,title:g.title,artist:g.artist,
    cover:g.cover,count:g.songs.length,
    song_ids:g.songs.sort((a,b)=>byDateG(a.x,b.x)).slice(0,50).map(it=>it.id)});}
 for(const it of out){
  if(!it.cover||!/^\/api\/cover\/s[0-9a-f]{16}/.test(it.cover))
   it.cover=it.song_ids&&it.song_ids[0]
    ?"/api/cover/"+it.song_ids[0]+"?v=12":"/icon.svg";
  it.thumbnail=it.cover;}
 out.sort((a,b)=>b.at-a.at);
 const readSet=new Set(notif.readKeys);
 for(const it of out)it.read=readSet.has(it.key)||it.at<=notif.seenAt;
 return{items:out.slice(0,limit||50),total:out.length,unread:out.filter(x=>!x.read).length,
  prefs,seenAt:notif.seenAt};}
const _notifCache=new WeakMap();
const _importTitleCache=new WeakMap();
function notificationsCached(raw,auth,me,limit){
 /* Presence heartbeats (every ~30s per listener) recomputed the
    whole bell; memoize 60s per index+user+profile+read-state. */
 const pid=pidOf(me),n=notifOf(me.user,pid);
 const key=[me.user.id,pid,kidsOn(me)?"k":"",n.seenAt,
  (n.readKeys||[]).length,(n.readKeys||[]).slice(-3).join(","),
  JSON.stringify(n.prefs),
  (dataOf(me.user,pid).followed||[]).join("|")].join("~");
 let byKey=_notifCache.get(raw);
 const hit=byKey&&byKey.get(key);
 if(hit&&Date.now()-hit.at<60000)
  return{...hit.val,items:hit.val.items.slice(0,limit||50)};
 const val=notificationsFor(raw,auth,me,500);
 if(!byKey){byKey=new Map();_notifCache.set(raw,byKey);}
 if(byKey.size>200)byKey.clear();
 byKey.set(key,{at:Date.now(),val});
 return{...val,items:val.items.slice(0,limit||50)};}
async function shareTokenHash(env,token){
 const sig=await crypto.subtle.sign("HMAC",await hmacKey(env),
  new TextEncoder().encode("share|"+token));
 return b64u(sig);}
function newShareToken(){return b64u(crypto.getRandomValues(new Uint8Array(18)));}
async function verifyPin(user,pin){
 if(!user||!validPin(pin))return false;
 if(user.kidsPin&&user.kidsPin.hash){
  const hp=await hashPw(String(pin),user.kidsPin.salt);
  if(hp.hash===user.kidsPin.hash)return true;}
 /* PIN set in the app is synced as a hash in data.extra; the server
    stores it as kidsPinClientHash and verifies against it, so a PIN
    set on the phone is enforced here even before /kids-pin is used */
 const ch=user.kidsPinClientHash||
  (user.data&&user.data.extra&&
   (user.data.extra.parentPinHash||user.data.extra.kidsPinHash));
 if(ch&&/^[0-9a-f]{64}$/.test(String(ch))){
  const dig=await crypto.subtle.digest("SHA-256",
   new TextEncoder().encode("ym:"+String(pin)));
  const hex=[...new Uint8Array(dig)]
   .map(x=>x.toString(16).padStart(2,"0")).join("");
  if(hex===ch)return true;}
 return false;}
const hasPin=user=>!!(user&&((user.kidsPin&&user.kidsPin.hash)||
 user.kidsPinClientHash||
 (user.data&&user.data.extra&&
  (user.data.extra.parentPinHash||user.data.extra.kidsPinHash))));
const validPin=p=>/^\\d{4,8}$/.test(String(p||""));
/* Search normalization: Hebrew/Yiddish/English, nikud and final-letter
   folding, common spelling folds, then typo tolerance by edit distance. */
function normSearch(s){
 let t=String(s||"").toLowerCase().normalize("NFD")
  .replace(/[\\u0300-\\u036f\\u0591-\\u05c7]/g,"")
  .replace(/ך/g,"כ").replace(/ם/g,"מ").replace(/ן/g,"נ")
  .replace(/ף/g,"פ").replace(/ץ/g,"צ")
  .replace(/ײ/g,"יי").replace(/ױ/g,"וי").replace(/אַ/g,"א")
  .replace(/['׳’`]/g,"")
  .replace(/[^a-z0-9\\u0590-\\u05ff]+/g," ").trim();
 return t;}
function editDist(a,b,cap){
 if(Math.abs(a.length-b.length)>cap)return cap+1;
 let prev=Array.from({length:b.length+1},(_,i)=>i);
 for(let i=1;i<=a.length;i++){
  const cur=[i];let best=i;
  for(let j=1;j<=b.length;j++){
   cur[j]=Math.min(prev[j]+1,cur[j-1]+1,prev[j-1]+(a[i-1]===b[j-1]?0:1));
   if(cur[j]<best)best=cur[j];}
  if(best>cap)return cap+1;
  prev=cur;}
 return prev[b.length];}
const _SYN_PAIRS="shalom שלום|simcha שמחה|nigun ניגון|wedding חתונה|hora הארא הורה|yidden יודן אידן|kalman kalmy קלמי|schwartz schwarcz שווארץ|gutman guttman גוטמאן|falkowitz פאלקאוויטש פלקוביץ|schnitzler שניצלער|samet סאמעט|hershy הערשי|zanvil זאנוויל זיינוויל|weinberger וויינבערגער ויינברגר|lipa ליפא|shabbos shabbat שבת|choir מקהלה|acapella אקאפלה|children ילדים|zemirot זמירות|dance טאנץ|kumzitz קומזיץ|menucha מנוחה|kol קול|dodi דודי|chaim חיים|moshe משה|yossi יוסי|dovid דוד|ari ארי|gold גאלד גולד|klein קליין|weiss ווייס|fried פריד|friedman פרידמן|levine לוין|avraham אברהם|benny בני|tyh טנקיו|miami מיאמי|shir שיר|likrat לקראת|yehudi יהודי|adir אדיר|bobov באבוב|heilig הייליג|regesh רגש|album אלבום|video ווידעא|live לייוו|remix רמיקס|medley מחרוזת|cover קאווער|new ניי חדש|song ניגון שיר|singer זינגער|artist זינגער|hashem השם|thank טנקיו|you יו|mordechai מרדכי|ben בן|david דוד|yaakov יעקב|shwekey שוואקי|shmueli שמואלי|ungar אונגאר|baruch ברוך|sruly שרולי|green גרין|goldwag גולדוואג|pini פיני|einhorn איינהורן|leiby לייבי|moskowitz מאשקאוויטש|yoeli יואלי|michoel מיכאל|shloime שלומי|gertner גערטנער|velvel וועלוול|feldman פעלדמאן|nachas נחת|yiddish אידיש|satmar סאטמאר|malchus מלכות|shira שירה|yedidim ידידים|neshama נשמה|kapella קאפלה|romemu רוממו|abish אביש|brodt בראדט|ahrele אהרלע|akiva עקיבא|amram עמרם|adar עדר|hill היל|avrumi אברומי|weinberg וינברג|beri בערי|weber וועבער|dovy דובי|meisels מייזעלס|dudi דודי|kalish קאליש|isaac אייזיק|honig האניג|joey יוסף|newcomb ניוקומב|levy לוי|matt מאט|dubb דאב|menachem מנחם|mendel מענדל|roth ראטה|mendy מענדי|tischler טישלר|motty מאטי|ilowitz אילאוויטש|shai שי|abramson אברמסון|shimmy שמעי|engel ענגעל|shlomo שלמה|yakov יעקב|shmuel שמואל|shulem שלום|tzali בצלאל|yechiel יחיאל|schron שראן|yehuda יהודה|yidi יודי|yoel יואל|yonason יונתן|yoni יוני|yosef יוסף|yossi יוסי|zusha זושא|nachman נחמן|gershy גערשי|hershel הערשל|rosenberg ראזענבערג|cheskie יחזקי|feuerwerker פייערווערגער|twerski טווערסקי|lauber לויבער|shmili שמילי|landau לאנדא|berel בערל|faiden פיידן|bleich בלייך|lazer אליעזר|weinstock וויינשטאק|avrumy אברמי|chananya חנניה|rotenberg רוטנברג|elbogen עלבויגן|sendy סנדי|oppman אופמן|cohen כהן|steinmetz שטיינמענץ|werdyger ווערדיגער|gross גרוס|davidowitz דוידוביץ|elchanan אלחנן|begun ביגון|feder פעדער|duvid דוד|schmeltzer שמעלצער|hanan חנן|harel הראל|tal טל|damen דמן|eisenberg אייזנבערג|goldman גאלדמאן|laufer לאופר|kraus קרויס|atias אטיאס|naftali נפתלי|blumenthal בלומנטל|fuchs פוקס|knopfler קנאפלער|pinches פינחס|wieder ווידער|shmuel שמואל|chaim חיים|genuth גענוד|chili חילי|stern שטערן|don דן|desser דעססער|braver בראווער|zev זאב|zigelbaum זיגלבוים|lebovits לעבאוויטש|gutman גוטמאן|yissocher יששכר|binyamin בנימין|weingarten וויינגארטן|rothschild רוטשילד|yermie ירמי|bialostozky ביאלוסטוצקי|israeli ישראלי|rotberg רוטברג|farbreng פארברענג|holczler האלצלער|daitsch דייטש|shmaya שמעי|mareches מערכת|anshel אנטשי|ushi אושי|landesman לנדסמן|gross גרוס|webber וועבער|pinkie פינקי|yiftach יפתח|dekel דקל|dermer דערמער|rozenfeld רוזנפלד|braun ברוין|kluger קלוגר|solomon סלמון|dvash דבש|kraus קראוס|fleishman פליישמן|eidenson איידנסון|eckstein עקשטיין|shenker שנקר|tabak טאבאק|toledano טולידאנו|rosenfeld רוזנפלד|freund פריינד|teichman טייכמאן|jerufi גרופי|brandwein ברנדויין|choir מקהלת|boys בחורים|slow לאט|fast שנעל|lively לעבעדיג|happy פרייליך|relax רואיג|chizuk חיזוק|classic קלאסיש|instrumental אינסטרומענטאל|remix רמיקס|chanukah חנוכה|purim פורים|pesach פסח|sukkos סוכות|shavuos שבועות|rosh ראש|hashana השנה|yom יום|kippur כיפור|elul אלול|chuppah חופה|badeken באדעקן|mitzvah מצוה|tanz טאנץ|freilach פרייליך|march מארש|waltz וואלץ|niggun ניגון|zemer זמר|piyut פיוט|tefillah תפילה|davening דאווענען|kumzits קומזיץ|farbrengen פארברענגען|lechaim לחיים|mazal מזל|tov טוב|chosson חתן|kallah כלה|aufruf אויפרוף|sheva שבע|brachos ברכות|birchas ברכת|kohanim כהנים|hamechaye המחיה|ashrei אשרי|hallel הלל|shacharis שחרית|mincha מנחה|maariv מעריב|kaddish קדיש|kedusha קדושה|borechu ברכו|shema שמע|amida עמידה|yishtabach ישתבח|baruch ברוך|sheamar שאמר|hodu הודו|lashem להשם|ki כי|tov טוב|leolam לעולם|chasdo חסדו|eishes אשת|chayil חיל|shalom שלום|aleichem עליכם|malachei מלאכי|hashareis השרת|ribbono רבונו|shel של|olam עולם|tate טאטע|mame מאמע|kinder קינדער|yiddishe אידישע|velt וועלט|nachas נחת|geshmak געשמאק|heimish היימיש|chassidish חסידיש|yeshiva ישיבה|bochur בחור|bochurim בחורים|rebbe רבי|tzaddik צדיק|geulah גאולה|moshiach משיח|yerushalayim ירושלים|jerusalem ירושלים|israel ישראל|eretz ארץ|torah תורה|mitzvos מצוות|shabbos שבת|yom יום|tov טוב|simchas שמחת|beis בית|hashoeva השואבה|lag לג|baomer בעומר|tu טו|bishvat בשבט|chanuka חנוכה|menorah מנורה|dreidel דריידל|sukkah סוכה|lulav לולב|esrog אתרוג|matzah מצה|seder סדר|afikomen אפיקומן|megillah מגילה|hamantasch המן|tash המן";
const _synMap=new Map();
for(const grp of _SYN_PAIRS.split("|")){const ws=grp.split(" ").map(normSearch).filter(Boolean);
 for(const w of ws){if(!_synMap.has(w))_synMap.set(w,new Set());for(const v of ws)_synMap.get(w).add(v)}}
const _STOPW=new Set(["the","ft","feat","featuring","official","audio","mp3","hd","a","an","and"]);
function qVarsOf(qTokens){return qTokens.map(t=>[t,...[...(_synMap.get(t)||[])].filter(v=>v!==t)].slice(0,6))}
let _aliasByCanon=null;let _canonNorm=null;
function aliasByCanon(){if(_aliasByCanon)return _aliasByCanon;_aliasByCanon=new Map();
 for(const[k,v]of Object.entries(CANON)){if(!_aliasByCanon.has(v))_aliasByCanon.set(v,[]);
  _aliasByCanon.get(v).push(k)}return _aliasByCanon}
function _tokScoreS(vars,hayToks,haySet){
 let best=0;
 for(const v of vars){
  if(haySet&&haySet.has(v))return 50;
  for(const ht of hayToks){
   if(v.length>=2&&ht.startsWith(v))best=Math.max(best,38);
   else if(ht.length>=3&&v.startsWith(ht))best=Math.max(best,30);
   else if(v.length>=3&&ht.includes(v))best=Math.max(best,22);}
  if(best>=30)continue;
  if(v.length>=4){const cap=v.length>=8?2:1;
   for(const ht of hayToks){
    if(Math.abs(ht.length-v.length)>cap)continue;
    if(ht[0]!==v[0]&&ht[1]!==v[1])continue;
    const d=editDist(v,ht,cap);
    if(d<=cap)best=Math.max(best,30-d*7)}}}
 return best}
function searchScore(nq,qTokens,hay,vars){
 if(!hay||!nq)return 0;
 vars=vars||qVarsOf(qTokens);
 const hayToks=hay.split(" ").filter(Boolean),haySet=new Set(hayToks);
 let score=0;
 for(let i=0;i<qTokens.length;i++){
  const best=_tokScoreS(vars[i],hayToks,haySet);
  if(!best)return 0;
  score+=best}
 if(hay===nq)score+=320;
 else if(hay.startsWith(nq))score+=150;
 else if(hay.includes(nq))score+=100;
 return score}
/* Owner alerts: recorded in Admin (alerts + feedback) at most once per
   key per 6 hours; email/webhook only if configured in worker secrets. */
function alertDecision(auth,key,title,detail){
 auth.alertState=(auth.alertState&&typeof auth.alertState==="object")?auth.alertState:{};
 const now=Date.now();
 if(now-(auth.alertState[key]||0)<6*3600000)return false;
 auth.alertState[key]=now;
 auth.alerts=Array.isArray(auth.alerts)?auth.alerts:[];
 auth.alerts.unshift({id:"al"+now.toString(36)+Math.random().toString(36).slice(2,8),
  key,title,detail:String(detail||"").slice(0,500),at:now,ack:false});
 auth.alerts=auth.alerts.slice(0,200);
 auth.feedback=Array.isArray(auth.feedback)?auth.feedback:[];
 auth.feedback.unshift({id:"fb"+now.toString(36)+Math.random().toString(36).slice(2,8),
  uid:"system",name:"YidMusic",email:"",text:"Alert: "+title+(detail?" — "+detail:""),
  source:"website",device:"server",version:"",at:now,status:"new"});
 auth.feedback=auth.feedback.slice(0,2000);
 return true;}
async function sendExternalAlert(env,title,detail){
 const jobs=[];
 if(env.ALERT_WEBHOOK_URL)
  jobs.push(fetch(env.ALERT_WEBHOOK_URL,{method:"POST",
   headers:{"content-type":"application/json"},
   body:JSON.stringify({title,detail,at:new Date().toISOString()})}).catch(()=>null));
 if(env.RESEND_API_KEY&&env.ALERT_EMAIL)
  jobs.push(fetch("https://api.resend.com/emails",{method:"POST",
   headers:{"content-type":"application/json",
    authorization:"Bearer "+env.RESEND_API_KEY},
   body:JSON.stringify({from:env.ALERT_FROM||"YidMusic <onboarding@resend.dev>",
    to:[env.ALERT_EMAIL],subject:"YidMusic alert: "+title,
    text:title+"\\n\\n"+(detail||"")})}).catch(()=>null));
 await Promise.allSettled(jobs);
 return{email:!!(env.RESEND_API_KEY&&env.ALERT_EMAIL),webhook:!!env.ALERT_WEBHOOK_URL};}

async function _handleFetch(req,env,ctx){
 const u=new URL(req.url);
 /* Account-store refresh only where account data is read: stream/
    warm/cover/status/static must not pay a DO round-trip (1102 /
    slow-start). currentUser refreshes lazily on a session-cache
    miss, which covers every signed-in route below. */
 const _skipAuthFresh=u.pathname==="/api/status"||u.pathname==="/icon.svg"||
  u.pathname==="/sw.js"||u.pathname==="/manifest.json"||
  u.pathname==="/privacy"||u.pathname==="/terms"||
  u.pathname.startsWith("/api/stream/")||u.pathname.startsWith("/api/warm/")||
  u.pathname.startsWith("/api/cover/")||u.pathname.startsWith("/api/artist-img/")||
  u.pathname==="/api/ingest"||u.pathname==="/api/index-meta"||
  u.pathname.startsWith("/api/debug/");
 if(!_skipAuthFresh)try{await authFresh(env,false);}catch(e){}
 const safeDec=s=>{try{return decodeURIComponent(s);}catch(e){return String(s||"");}};/* malformed %-encoding must 404, not throw CF HTML */

 /* sign-in gate: without sign-in nobody enters at all */
 const internal=!!env.INGEST_SECRET&&req.headers.get("x-secret")===env.INGEST_SECRET;
 const openPath=u.pathname==="/icon.svg"||u.pathname==="/manifest.json"||u.pathname==="/sw.js"||
  u.pathname==="/privacy"||u.pathname==="/terms"||
  u.pathname==="/api/status"||u.pathname.startsWith("/api/auth/");
 if(u.pathname==="/privacy"||u.pathname==="/terms")
   return new Response(u.pathname==="/privacy"?PRIVACY_HTML:TERMS_HTML,
     {headers:{"content-type":"text/html;charset=utf-8","cache-control":"no-cache"}});
 let me=null;
 if(!internal&&req.method==="GET"&&
    (u.pathname.startsWith("/api/stream/")||u.pathname.startsWith("/api/warm/")))
   me=await streamAuthFast(env,req);
 if(!openPath&&!internal&&!me){
   me=await currentUser(env,req,ctx);
   if(!me){
     if(u.pathname.startsWith("/api/"))
       return Response.json({error:"sign in required"},{status:401,headers:{"cache-control":"no-store"}});
     return new Response(LOGIN_HTML,{headers:{"content-type":"text/html;charset=utf-8","cache-control":"no-store","x-content-type-options":"nosniff","referrer-policy":"same-origin"}});}
   const st=me.auth.settings||{};
   if(st.maintenance&&!isVerifiedAdmin(me.user)&&u.pathname!=="/api/auth/me")
     return Response.json({error:"YidMusic is closed for a short time. Please try again later."},
      {status:503,headers:{"cache-control":"no-store"}});
 }
/* additions routes: signed-in only (gate above already ran) */
 if((u.pathname.startsWith("/api/playlists/")||u.pathname==="/api/notifications"||
    u.pathname.startsWith("/api/notifications/")||u.pathname==="/api/radio"||
    u.pathname==="/api/mixes"||u.pathname.startsWith("/api/mixes/")||
    u.pathname==="/api/charts"||u.pathname.startsWith("/api/me/")||
    u.pathname.startsWith("/api/catalog/")||u.pathname.startsWith("/api/clip")||
    u.pathname==="/api/search"||u.pathname==="/api/warm"||u.pathname==="/api/kinds")&&
    !(u.pathname==="/api/me/data"&&req.method==="POST")){
  const json=(o,s=200,h={})=>Response.json(o,{status:s,headers:{"cache-control":"no-store",...h}});
  if(!me)return json({error:"sign in required"},401);
  const pid=pidOf(me),uid=me.user.id;
  const rl=(name,limit)=>authRateHit(name+"|"+uid+"|"+clientIp(req),limit,3600000);
  const bodyOf=async()=>req.method==="POST"?(await req.json().catch(()=>({}))):{};
  const saveErr=()=>json({error:"Please try again in a moment."},503);
  /* Restricted-feature enforcement: canUse existed but nothing
     called it, so turning premium on would have restricted
     nothing server-side. Free/premium-off = no change today. */
  const premiumErr=(auth,feature)=>canUse(auth,me.user,feature)?null
   :json({error:"This is a premium feature",premium:true,feature},403);
  try{
  /* ---- shared playlists ---- */
  if(u.pathname==="/api/playlists/share"&&req.method==="POST"){
   if(kidsOn(me))return json({error:"Sharing is off in Kids mode"},403);
   {const _pe=premiumErr(authOf(await idx(env,false,ctx)),"sharedPlaylists");
    if(_pe)return _pe;}
   if(rl("share-create",20))return json({error:"Too many shares. Please wait a little."},429);
   const body=await bodyOf();
   const raw=await idx(env,false,ctx),byTok=tokMapOf(raw);
   let ids=Array.isArray(body.ids)?[...new Set(body.ids.filter(isTokId))].slice(0,500):[];
   const dropped=ids.filter(id=>{const s=byTok.get(id);return !s||!playableItem(s);}).length;
   ids=ids.filter(id=>{const s=byTok.get(id);return s&&playableItem(s);});
   const name=noLinks(String(body.name||"Playlist")).slice(0,80)||"Playlist";
   const playlistId=body.playlistId?String(body.playlistId).slice(0,40):null;
   let parts=null;
   if(body.kind==="wedding"&&Array.isArray(body.parts)){
    parts=body.parts.slice(0,6).map(p=>({key:String(p.key||"").slice(0,30),
     name:noLinks(String(p.name||"")).slice(0,60),count:clampInt(p.count,0,500,0)}));}
   const token=newShareToken(),tokenHash=await shareTokenHash(env,token);
   let out=null,err=null;
   try{await saveAuth(env,auth=>{
    auth.playlists=Array.isArray(auth.playlists)?auth.playlists:[];
    const mine=auth.playlists.filter(p=>p.owner===uid);
    let entry=playlistId?mine.find(p=>p.playlistId===playlistId&&
     (!p.pid||p.pid===pid)):null;/* same playlist id in two profiles = two shares */
    if(body.private||body.visibility==="private"||body.shared===false){
     /* Private toggle actually revokes: the old link stops working */
     const before=auth.playlists.length;
     auth.playlists=auth.playlists.filter(p=>
      !(p.owner===uid&&playlistId&&p.playlistId===playlistId)&&
      !(p.owner===uid&&body.shareId&&p.id===body.shareId));
     out={private:true,revoked:auth.playlists.length<before};
     return;}
    /* Re-sharing rotates the token: the server only stores a hash, so
       it cannot hand back the old link; returning url:null made the
       app fabricate a broken ?pl=<shareId> link. A fresh link is
       issued and every older link for this playlist stops working. */
    if(!entry){
     if(mine.length>=50){err="You have too many shared playlists (50). Revoke one first.";return;}
     if(auth.playlists.length>=5000){err="Sharing is full right now. Please try later.";return;}
     entry={id:"sp"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
      owner:uid,playlistId,created:Date.now(),saves:0};
     auth.playlists.push(entry);}
    entry.name=name;entry.ids=ids;entry.tokenHash=tokenHash;entry.pid=pid;
    entry.ownerName=body.showName?(me.user.name||null):null;
    entry.updated=Date.now();entry.rev=(entry.rev||0)+1;
    if(parts){entry.kind="wedding";entry.parts=parts;}
    out={shareId:entry.id,url:publicOrigin(u)+"/?pl="+token,count:ids.length,dropped};});}
   catch(e){return saveErr();}
   if(err)return json({error:err},400);
   return json({ok:true,...out});}
  if(u.pathname==="/api/playlists/share/update"&&req.method==="POST"){
   if(kidsOn(me))return json({error:"Sharing is off in Kids mode"},403);
   {const _pe=premiumErr(authOf(await idx(env,false,ctx)),"sharedPlaylists");
    if(_pe)return _pe;}
   if(rl("share-update",60))return json({error:"Too many updates. Please wait a little."},429);
   const body=await bodyOf();
   const raw=await idx(env,false,ctx),byTok=tokMapOf(raw);
   let ids=Array.isArray(body.ids)?[...new Set(body.ids.filter(isTokId))].slice(0,500):[];
   ids=ids.filter(id=>{const s=byTok.get(id);return s&&playableItem(s);});
   let out=null,err=null,code=400;
   try{await saveAuth(env,auth=>{
    const entry=(auth.playlists||[]).find(p=>p.id===body.shareId);
    if(!entry){err="Shared playlist not found";code=404;return;}
    if(entry.owner!==uid){err="Only the owner can change this share";code=403;return;}
    if(entry.pid&&entry.pid!==pid){err="Switch to that profile first";code=403;return;}
    entry.pid=pid;
    if(body.private||body.visibility==="private"||body.shared===false){
     auth.playlists=auth.playlists.filter(p=>p.id!==entry.id);
     out={shareId:entry.id,private:true,revoked:true};return;}
    if(body.name)entry.name=noLinks(String(body.name)).slice(0,80)||entry.name;
    entry.ids=ids;entry.updated=Date.now();entry.rev=(entry.rev||1)+1;
    if(body.showName!==undefined)entry.ownerName=body.showName?(me.user.name||null):null;
    out={shareId:entry.id,count:ids.length,rev:entry.rev};});}
   catch(e){return saveErr();}
   if(err)return json({error:err},code);
   return json({ok:true,...out});}
  if(u.pathname==="/api/playlists/share/revoke"&&req.method==="POST"){
   if(kidsOn(me))return json({error:"Sharing is off in Kids mode"},403);
   if(rl("share-revoke",60))return json({error:"Too many tries. Please wait a little."},429);
   const body=await bodyOf();let err=null,code=400,revoked=false;
   try{await saveAuth(env,auth=>{
    auth.playlists=Array.isArray(auth.playlists)?auth.playlists:[];
    const entry=auth.playlists.find(p=>
     (body.shareId&&p.id===body.shareId)||
     (body.playlistId&&p.owner===uid&&p.playlistId===body.playlistId));
    if(!entry)return;/* already off: turning off always succeeds */
    if(entry.owner!==uid){err="Only the owner can revoke this share";code=403;return;}
    auth.playlists=auth.playlists.filter(p=>p.id!==entry.id);
    revoked=true;});}
   catch(e){return saveErr();}
   if(err)return json({error:err},code);
   return json({ok:true,revoked,private:true});}
  if(u.pathname==="/api/playlists/mine"&&req.method==="GET"){
   if(kidsOn(me))return json({error:"Sharing is off in Kids mode"},403);
   const auth=authOf(await idxFresh(env,ctx,4000)||await idx(env,false,ctx));
   const items=(auth.playlists||[]).filter(p=>p.owner===uid&&
     (!p.pid||p.pid===pid))
    .sort((a,b)=>(b.updated||0)-(a.updated||0))
    .map(p=>({shareId:p.id,playlistId:p.playlistId||null,name:p.name,
     count:(p.ids||[]).length,updated:p.updated||null,rev:p.rev||1,
     saves:p.saves||0,kind:p.kind||"playlist",showName:!!p.ownerName}));
   return json({items});}
  if((u.pathname==="/api/playlists/shared"&&req.method==="GET")||
     (u.pathname==="/api/playlists/shared/save"&&req.method==="POST")){
   if(kidsOn(me))return json({error:"Sharing is off in Kids mode"},403);
   const body=await bodyOf();
   const token=String(u.searchParams.get("token")||body.token||"").slice(0,120);
   if(rl("shared-resolve",60))return json({error:"Too many tries. Please wait a little."},429);
   if(!token)return json({error:"Link not found"},404);
   const tokenHash=await shareTokenHash(env,token);
   const raw=await idxFresh(env,ctx,4000)||await idx(env,false,ctx),
     auth=authOf(raw),groups=catalogGroups(raw);
   const entry=(auth.playlists||[]).find(p=>p.tokenHash===tokenHash);
   if(!entry)return json({error:"This link does not work anymore"},404);
   const byTok=tokMapOf(raw),kids=kidsOn(me);
   const songs=(entry.ids||[]).map(id=>byTok.get(id)).filter(s=>s&&playableItem(s))
    .filter(s=>!kids||isKidsItem(s,caOfSong(groups,s),auth));
   if(u.pathname==="/api/playlists/shared")
    return json({name:entry.name,ownerName:entry.ownerName||null,
     kind:entry.kind||"playlist",parts:entry.parts||null,
     count:songs.length,updated:entry.updated||null,rev:entry.rev||1,
     ids:songs.map(s=>tok(s.id)),
     songs:songs.map(s=>slimSongOut(s,groups,raw))});
   {const _pe=premiumErr(auth,"sharedPlaylists");if(_pe)return _pe;}
   if(rl("shared-save",30))return json({error:"Too many saves. Please wait a little."},429);
   let saved=null;
   try{await saveAuth(env,a2=>{
    const e2=(a2.playlists||[]).find(p=>p.id===entry.id);
    if(e2&&Date.now()-(e2.savesAt||0)>60000){e2.saves=(e2.saves||0)+1;e2.savesAt=Date.now();}
    const x=a2.users.find(y=>y.id===uid);if(!x)return;
    const data=JSON.parse(JSON.stringify(dataOf(x,pid)));
    data.playlists=Array.isArray(data.playlists)?data.playlists:[];
    saved={id:"pl"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
     name:entry.name,ids:songs.map(s=>tok(s.id)),created:Date.now(),
     updated:Date.now(),rev:1,sharedFrom:entry.id};
    data.playlists.unshift(saved);data.playlists=data.playlists.slice(0,100);
    setDataOf(x,pid,data);bumpDataRev(x,pid);});}
   catch(e){return saveErr();}
   return json({ok:true,playlist:saved});}
  if(u.pathname==="/api/playlists/import"&&req.method==="POST"){
   if(kidsOn(me))return json({error:"Import is for parents",needPin:true},403);
   if(rl("pl-import",30))return json({error:"Too many imports. Please wait a little."},429);
   const body=await bodyOf();
   if(typeof body.text!=="string"||!body.text.trim())
    return json({error:"Paste the playlist first"},400);
   if(body.text.length>50000)
    return json({error:"That playlist is too long to import"},413);
   const text=body.text;
   const raw=await idx(env,false,ctx),auth=authOf(raw),groups=catalogGroups(raw);
   const byTok=tokMapOf(raw);
   const norm=s2=>normA(noLinks(String(s2||"")));
   /* Title index cached per catalog array: rebuilding it (6.5k
      titles x3 keys) per import was a CPU/1102 hot path. */
   let _ti=_importTitleCache.get(raw);
   if(!_ti){_ti=new Map();
    for(const x of raw){if(!playableItem(x))continue;
     const ca=caOfSong(groups,x);
     const keys=[norm(ca.title),norm(ca.title+" "+ca.artist),
      norm(ca.artist+" "+ca.title)];
     for(const k of keys)if(k&&!_ti.has(k))_ti.set(k,x);}
    _importTitleCache.set(raw,_ti);}
   const titleIndex=_ti;
   const ids=[],idSet=new Set(),matched=[],unmatched=[];
   const pushSong=(song,line,via)=>{
    const id=tok(song.id);
    if(idSet.has(id)||ids.length>=500)return false;
    idSet.add(id);ids.push(id);
    const ca=caOfSong(groups,song);
    matched.push({line:noLinks(line).slice(0,120),id,
     title:ca.title,artist:ca.artist,via});
    return true;};
   const allLines=text.split(/\\r?\\n/).map(l=>l.trim()).filter(Boolean);
   const lines=allLines.slice(0,500);
   for(const line of lines){
    if(ids.length>=500)break;
    if(line.length>300){unmatched.push({line:noLinks(line).slice(0,120),
      reason:"line too long"});continue;}
    let song=null,via=null;
    const tokM=line.match(/\\bs[0-9a-f]{16}\\b/);
    const plM=line.match(/[?&]pl=([A-Za-z0-9_-]{10,120})/);
    if(plM){
     const h=await shareTokenHash(env,plM[1]);
     const entry=(auth.playlists||[]).find(p2=>p2.tokenHash===h);
     if(entry){for(const id of (entry.ids||[]).slice(0,500)){
       if(ids.length>=500)break;
       const sg=byTok.get(id);
       if(sg&&playableItem(sg))pushSong(sg,line,"shared-link");}
      continue;}}
    if(tokM){song=byTok.get(tokM[0]);via="id";}
    if(!song||!playableItem(song)){
     const cleaned=line.replace(/https?:\\/\\/\\S+/gi," ")
      .replace(/^\\d+[.)]\\s*/,"").trim();
     const parts=cleaned.split(/\\s+[-–—]\\s+/);
     const tries=[norm(cleaned)];
     if(parts.length>=2){tries.push(norm(parts[0]+" "+parts.slice(1).join(" ")));
      tries.push(norm(parts.slice(1).join(" ")+" "+parts[0]));
      tries.push(norm(parts[0]));}
     for(const t of tries)if(t&&titleIndex.has(t)){
      song=titleIndex.get(t);via="title";break;}}
    if(song&&playableItem(song)){
     if(!pushSong(song,line,via)&&matched.length<500)
      unmatched.push({line:noLinks(line).slice(0,120),
       reason:"already in the list"});}
    else if(unmatched.length<500)
     unmatched.push({line:noLinks(line).slice(0,120),
      reason:/https?:\\/\\//i.test(line)?"link not recognized":"song not found"});}
   const name=noLinks(String(body.name||"Imported playlist")).slice(0,80)||"Imported playlist";
   let saved=null;
   if(body.save===true&&ids.length){
    try{await saveAuth(env,a2=>{
     const x=a2.users.find(y=>y.id===uid);if(!x)return;
     const data=JSON.parse(JSON.stringify(dataOf(x,pid)));
     data.playlists=Array.isArray(data.playlists)?data.playlists:[];
     saved={id:"pl"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
      name,ids:ids.slice(0,500),created:Date.now(),updated:Date.now(),rev:1};
     data.playlists.unshift(saved);data.playlists=data.playlists.slice(0,100);
     setDataOf(x,pid,data);bumpDataRev(x,pid);});}
    catch(e){return saveErr();}}
   return json({ok:true,name,ids,count:ids.length,
    matched,unmatched,saved,
    truncated:allLines.length>lines.length||ids.length>=500});}
  /* ---- notifications ---- */
  if(u.pathname==="/api/notifications"&&req.method==="GET"){
   if(kidsOn(me))return json({error:"Notifications are for parents",needPin:true},403);
   const raw=await idx(env,false,ctx),auth=authOf(raw);
   const limit=clampInt(u.searchParams.get("limit"),1,500,50);
   const out=notificationsCached(raw,auth,me,limit);
   if(u.searchParams.get("count")==="1")
    return json({unread:out.unread,prefs:out.prefs});
   return json(out);}
  if(u.pathname==="/api/notifications/read"&&req.method==="POST"){
   if(kidsOn(me))return json({error:"Notifications are for parents",needPin:true},403);
   if(rl("notif-read",30))return json({error:"Too many tries. Please wait a little."},429);
   const body=await bodyOf();
   try{await saveAuth(env,auth=>{
    const x=auth.users.find(y=>y.id===uid);if(!x)return;
    const n=notifOf(x,pid);
    if(body.all){n.seenAt=Date.now();n.readKeys=[];}
    else if(Array.isArray(body.keys)){
     const set=new Set(n.readKeys);
     for(const k of body.keys.slice(0,200))set.add(String(k).slice(0,200));
     n.readKeys=[...set].slice(-200);}
    setNotifOf(x,pid,n);});}
   catch(e){return saveErr();}
   return json({ok:true});}
  if(u.pathname==="/api/notifications/prefs"&&req.method==="POST"){
   if(kidsOn(me))return json({error:"Settings are for parents",needPin:true},403);
   const body=await bodyOf();let prefs=null;
   try{await saveAuth(env,auth=>{
    const x=auth.users.find(y=>y.id===uid);if(!x)return;
    const n=notifOf(x,pid);
    for(const k of["albums","followed","weddings","playlistShares"])
     if(body[k]!==undefined)n.prefs[k]=!!body[k];
    setNotifOf(x,pid,n);prefs=n.prefs;});}
   catch(e){return saveErr();}
   return json({ok:true,prefs});}
  if(u.pathname==="/api/kinds"&&req.method==="GET"){
   const raw=await idx(env,false,ctx),auth=authOf(raw);
   if(_kindsCache.list===raw&&_kindsCache.val&&!kidsOn(me))
    return json(_kindsCache.val);
   const{groups,items}=catalogItems(raw,auth,me);
   const cls={},tags={};
   for(const it of items){const cl=classify(it.x,groups,it.ca);
    cls[cl.cls]=(cls[cl.cls]||0)+1;
    for(const t of cl.tags)tags[t]=(tags[t]||0)+1;}
   const cover={};const _ci=coverIndex(raw);
   for(const it of items){const k=(_ci.resolve.get(it.x.id)||{}).kind||"placeholder";
    cover[k]=(cover[k]||0)+1;}
   const val={cls,tags,cover,albums:groups.albums.length,
    weddings:groups.weddings.length,total:items.length};
   if(!kidsOn(me))_kindsCache={list:raw,val};
   return json(val);}
  /* ---- radio / mixes / charts / search ---- */
  if(u.pathname==="/api/radio"&&req.method==="GET"){
   {const _pe=premiumErr(authOf(await idx(env,false,ctx)),"radio");if(_pe)return _pe;}
   if(rl("radio",120))return json({error:"Too many tries. Please wait a little."},429);
   const raw=await idx(env,false,ctx),auth=authOf(raw);
   const seedId=String(u.searchParams.get("seed")||"");
   const limit=clampInt(u.searchParams.get("limit"),1,500,50);
   const exclude=new Set(String(u.searchParams.get("exclude")||"").split(",").filter(isTokId).slice(0,100));
   const{groups,items}=catalogItems(raw,auth,me);
   const seed=items.find(it=>it.id===seedId);
   if(!seed)return json({error:"Song not found"},404);
   const data=dataOf(me.user,pid);
   const liked=new Set(data.liked||[]),history=new Set((data.history||[]).slice(0,100));
   const disliked=new Set([...(data.disliked||[]),...(data.notInterested||[])]);
   const seedAlb=groups.albumOf.get(seed.x.id),seedWed=groups.weddingOf.get(seed.x.id);
   const seedYear=yearOf(seed.x)?+yearOf(seed.x):null;
   const day=new Date().toISOString().slice(0,10);
   const coArtists=new Set(seed.ca.artists);
   const scored=[];
   for(const it of items){
    if(it.id===seedId||exclude.has(it.id)||disliked.has(it.id))continue;
    const alb=groups.albumOf.get(it.x.id),wed=groups.weddingOf.get(it.x.id);
    if(seedAlb&&alb&&alb.key===seedAlb.key)continue;
    if(!seedWed&&wed)continue;
    const clIt=classify(it.x,groups,it.ca),clSeed=classify(seed.x,groups,seed.ca);
    if(clIt.cls==="sample")continue;
    if(clSeed.tempo&&clIt.tempo&&clSeed.tempo!==clIt.tempo
       &&clSeed.tempo!=="mid"&&clIt.tempo!=="mid")continue;
    let score=hashStr(day+"|radio|"+seedId+"|"+it.id)%100/10;
    if(it.ca.artists.some(a=>coArtists.has(a)))score+=it.ca.artist===seed.ca.artist?50:30;
    if(seedWed&&wed)score+=wed.key===seedWed.key?20:5;
    const y=yearOf(it.x)?+yearOf(it.x):null;
    if(seedYear&&y&&Math.abs(y-seedYear)<=3)score+=10;
    if(it.x.kind===seed.x.kind)score+=10;
    if(clSeed.tempo&&clIt.tempo===clSeed.tempo)score+=25;
    score+=clIt.tags.filter(t=>clSeed.tags.includes(t)
      &&!["hebrew-yiddish","english","new"].includes(t)).length*8;
    if(liked.has(it.id))score+=15;
    if(history.has(it.id))score-=30;
    scored.push({...it,score});}
   scored.sort((a,b)=>b.score-a.score);
   const picked=spaceArtists(scored,limit,seed.ca.artist);
   return json({seed:seedId,reason:"Radio based on "+seed.ca.artist,
    items:picked.map(it=>it.id),
    songs:picked.map(it=>slimSongOut(it.x,groups,raw))});}
  if(u.pathname==="/api/mixes"&&req.method==="GET"){
   {const _pe=premiumErr(authOf(await idx(env,false,ctx)),"mixes");if(_pe)return _pe;}
   if(rl("mixes",120))return json({error:"Too many tries. Please wait a little."},429);
   const raw=await idx(env,false,ctx),auth=authOf(raw),groups=catalogGroups(raw);
   const defs=[{id:"daily",name:"Daily Mix"},...MOOD_MIXES.map(m=>({id:m.id,name:m.name}))];
   const out=defs.map(d=>{
    const picked=mixItems(d.id,raw,auth,me,50)||[];
    return{id:d.id,name:d.name,count:picked.length,
     cover:picked.length?"/api/cover/"+picked[0].id+"?v=12":null,
     updated:new Date().toISOString().slice(0,10)};});
   return json({items:out,note:"Every mix contains only its own kind. Slow is only slow, lively is only lively."});}
  if(u.pathname.startsWith("/api/mixes/")&&req.method==="GET"){
   {const _pe=premiumErr(authOf(await idx(env,false,ctx)),"mixes");if(_pe)return _pe;}
   if(rl("mixes",120))return json({error:"Too many tries. Please wait a little."},429);
   const mixId=safeDec(u.pathname.slice(11));
   const limit=clampInt(u.searchParams.get("limit"),1,500,50);
   const raw=await idx(env,false,ctx),auth=authOf(raw),groups=catalogGroups(raw);
   const picked=mixItems(mixId,raw,auth,me,limit);
   if(!picked)return json({error:"Mix not found"},404);
   const name=mixId==="daily"?"Daily Mix":(MOOD_MIXES.find(m=>m.id===mixId)||{}).name;
   return json({id:mixId,name,count:picked.length,
    items:picked.map(it=>it.id),
    songs:picked.map(it=>slimSongOut(it.x,groups,raw))});}
  if(u.pathname==="/api/charts"&&req.method==="GET"){
   {const _pe=premiumErr(authOf(await idx(env,false,ctx)),"charts");if(_pe)return _pe;}
   if(rl("charts",120))return json({error:"Too many tries. Please wait a little."},429);
   const period=["day","week","month","all"].includes(u.searchParams.get("period"))
    ?u.searchParams.get("period"):"week";
   const limit=clampInt(u.searchParams.get("limit"),1,500,50);
   const raw=await idxFresh(env,ctx,4000)||await idx(env,false,ctx),
     auth=authOf(raw),groups=catalogGroups(raw);
   const{items}=catalogItems(raw,auth,me);
   const byTok=new Map(items.map(it=>[it.id,it]));
   const now=Date.now(),ym=new Date(now).toISOString().slice(0,7);
   const weekDays=new Set();for(let i=0;i<7;i++)
    weekDays.add(new Date(now-i*86400000).toISOString().slice(0,10));
   const rows=[];
   for(const[id,c]of Object.entries(auth.charts||{})){
    const it=byTok.get(id);if(!it)continue;
    const _cc=classify(it.x,groups,it.ca).cls;
    if(_cc!=="single"&&_cc!=="album")continue;
    let plays=0;
    if(period==="all")plays=c.p||0;
    else if(period==="month")plays=(c.m||{})[ym]||0;
    else if(period==="day")plays=(c.d||{})[new Date(now).toISOString().slice(0,10)]||0;
    else for(const d of weekDays)plays+=(c.d||{})[d]||0;
    if(plays>0)rows.push({it,plays,seconds:c.s||0});}
   rows.sort((a,b)=>b.plays-a.plays||b.seconds-a.seconds);
   return json({period,generatedAt:now,
    note:"Real plays counted from listeners. Counting started when this feature shipped, so early charts may be short.",
    totalPlays:rows.reduce((a,r)=>a+r.plays,0),
    items:rows.slice(0,limit).map((r,i)=>({rank:i+1,id:r.it.id,plays:r.plays,
     song:slimSongOut(r.it.x,groups,raw)}))});}
  if(u.pathname==="/api/search"&&req.method==="GET"){
   if(rl("search",240))return json({error:"Too many searches. Please wait a little."},429);
   const q=String(u.searchParams.get("q")||"").slice(0,100).trim();
   const limit=clampInt(u.searchParams.get("limit"),1,500,50);
   const offset=clampInt(u.searchParams.get("offset"),0,100000,0);
   if(q.length<2)return json({q,songs:[],artists:[],albums:[],weddings:[],totals:{songs:0,artists:0,albums:0,weddings:0}});
   const raw=await idx(env,false,ctx),auth=authOf(raw);
   const{groups,items}=catalogItems(raw,auth,me);
   let qTokens=normSearch(q).split(" ").filter(Boolean);
   const _real=qTokens.filter(t=>!_STOPW.has(t));if(_real.length)qTokens=_real;
   const nq=qTokens.join(" "),qVars=qVarsOf(qTokens);
   const aliasArtists=new Set();
   if(!_canonNorm)_canonNorm=Object.entries(CANON)
    .map(([k,v])=>[normSearch(k),normSearch(v),v]);
   for(const[nk,nv,v]of _canonNorm)
    if(nk===nq||nv===nq)aliasArtists.add(v);
   const scored=[];
   for(const it of items){
    let _sn=_searchNormCache.get(it.x);
    if(!_sn){const _a0=groups.albumOf.get(it.x.id),_w0=groups.weddingOf.get(it.x.id);
     const _al=aliasByCanon();
     _sn={titleN:normSearch(it.ca.title),
      artistN:normSearch(it.ca.artists.join(" ")+" "+it.ca.artists.flatMap(a=>_al.get(a)||[]).join(" ")),
      albumN:_a0?normSearch(_a0.name):"",wedN:_w0?normSearch(_w0.name+" "+_w0.artist):"",
      extraN:normSearch((it.x.cls||"")+" "+(Array.isArray(it.x.tags)?it.x.tags.join(" "):"")+
       (it.x.cls==="wedding"?" wedding חתונה":it.x.cls==="album"?" album אלבום":
        it.x.cls==="video"?" video ווידעא":it.x.cls==="sample"?" sample פריוויו":""))};
     _searchNormCache.set(it.x,_sn);}
    const{titleN,artistN,albumN,wedN,extraN}=_sn;
    const alb=groups.albumOf.get(it.x.id);
    const wedG=groups.weddingOf.get(it.x.id);
    let score=0;
    if(it.ca.artists.some(a=>aliasArtists.has(a)))score+=60;
    /* every token must match somewhere (title/singer/album/wedding/tags),
       with EN<->HE variants and typo tolerance; exact title/singer win */
    let _all=true,_sum=0;
    for(let i=0;i<qTokens.length;i++){
     const _one=[qTokens[i]],_v=[qVars[i]];
     const _b=Math.max(searchScore(qTokens[i],_one,titleN,_v)*3,
       searchScore(qTokens[i],_one,artistN,_v)*2.6,
       albumN?searchScore(qTokens[i],_one,albumN,_v)*1.6:0,
       wedN?searchScore(qTokens[i],_one,wedN,_v)*1.6:0,
       extraN?searchScore(qTokens[i],_one,extraN,_v)*1.2:0);
     if(!_b){_all=false;break}_sum+=_b}
    if(_all)score+=_sum+
     (titleN===nq?320:titleN.startsWith(nq)?150:titleN.includes(nq)?100:0)+
     (artistN===nq?280:(" "+artistN+" ").includes(" "+nq+" ")?130:artistN.includes(nq)?70:0)+
     (it.x.is_new?4:0)-(it.x.cls==="sample"?25:0);
    if(score>0)scored.push({it,score});}
   scored.sort((a,b)=>b.score-a.score||byDateG(a.it.x,b.it.x));
   const artistMap=new Map();
   for(const{it,score}of scored){const a=it.ca.artist;
    if(!a||a==="YidMusic")continue;
    const cur=artistMap.get(a)||{name:a,score:0,count:0,cover:"/api/cover/"+it.id+"?v=12"};
    cur.score=Math.max(cur.score,score);cur.count++;artistMap.set(a,cur);}
   const albumMap=new Map(),wedMap=new Map();
   for(const{it,score}of scored){
    const alb=groups.albumOf.get(it.x.id),wed=groups.weddingOf.get(it.x.id);
    if(alb&&!albumMap.has(alb.key))albumMap.set(alb.key,{key:alb.key,name:alb.name,
     artist:alb.artist,year:alb.year||null,count:alb.list.length,score,
     cover:groupCoverInfo(alb.list,raw).url});
    if(wed&&!wedMap.has(wed.key))wedMap.set(wed.key,{key:wed.key,name:wed.name,
     artist:wed.artist,day:wed.day||null,count:wed.list.length,score,
     cover:groupCoverInfo(wed.list,raw).url});}
   /* directory singers with no songs yet are still findable by
      their English or Hebrew name */
   artistDir();
   for(const a of (kidsOn(me)?[]:_ARTDIR)){/* directory singers are not kids-filtered */
    if(artistMap.has(a.name))continue;
    const hay=a._hayN||(a._hayN=normSearch(a.en+" "+a.he+" "+a.name));
    const sc=searchScore(nq,qTokens,hay,qVars)*3;
    if(sc>0)artistMap.set(a.name,{name:a.name,score:sc+40,count:0,
     cover:dirImgUrl(a)});}
   const followed=new Set(dataOf(me.user,pid).followed||[]);
   const _arts=[...artistMap.values()].sort((a,b)=>b.score-a.score);
   const _albs=[...albumMap.values()].sort((a,b)=>b.score-a.score);
   const _weds=[...wedMap.values()].sort((a,b)=>b.score-a.score);
   return json({q,offset,limit,
    totals:{songs:scored.length,artists:_arts.length,albums:_albs.length,weddings:_weds.length},
    songs:scored.slice(offset,offset+limit).map(({it})=>slimSongOut(it.x,groups,raw)),
    artists:_arts.slice(0,100)
     .map(a=>({...a,score:undefined,following:followed.has(a.name)})),
    albums:_albs.slice(0,100)
     .map(a=>({...a,score:undefined})),
    weddings:_weds.slice(0,100)
     .map(a=>({...a,score:undefined}))});}
  if(u.pathname==="/api/warm"&&req.method==="POST"){
   if(rl("warm",60))return json({error:"Too many tries. Please wait a little."},429);
   const body=await bodyOf();
   const ids=Array.isArray(body.ids)?body.ids.filter(isTokId).slice(0,20):[];
   const raw=await idx(env,false,ctx),auth=authOf(raw),groups=catalogGroups(raw);
   const byTok=tokMapOf(raw);let warmed=0;
   await Promise.all(ids.map(async id=>{
    const s=byTok.get(id);
    if(!s||!playableItem(s))return;
    if(kidsOn(me)&&!isKidsItem(s,caOfSong(groups,s),auth))return;
    if(await fillPrefix(env,s,ctx).catch(()=>false))warmed++;}));
   return json({ok:true,warmed,asked:ids.length});}
  /* ---- catalog delta ---- */
  if(u.pathname==="/api/catalog/delta"&&req.method==="GET"){
   if(rl("delta",60))return json({error:"Too many tries. Please wait a little."},429);
   const since=clampInt(u.searchParams.get("since"),0,4102444800000,0);
   const limit=clampInt(u.searchParams.get("limit"),1,500,500);
   const raw=await idx(env,false,ctx),auth=authOf(raw);
   const{groups,items}=catalogItems(raw,auth,me);
   const _eff=it=>it.x.added||Date.parse(it.x.date)||1;
   const fresh=items.filter(it=>_eff(it)>since)
    .sort((a,b)=>_eff(a)-_eff(b)||String(a.x.id).localeCompare(String(b.x.id)));
   const page=fresh.slice(0,limit);
   while(page.length&&page.length<fresh.length&&_eff(fresh[page.length])===_eff(page[page.length-1]))page.push(fresh[page.length]);
   return json({since,nextSince:page.length?_eff(page[page.length-1]):since,total:fresh.length,
    hasMore:fresh.length>page.length,count:page.length,
    items:page.map(it=>slimSongOut(it.x,groups,raw))});}
  /* ---- clip validation ---- */
  if(u.pathname==="/api/clip/validate"&&(req.method==="GET"||req.method==="POST")){
   const body=await bodyOf();
   const songId=String(u.searchParams.get("song")||body.song||"");
   const t=Math.max(0,Math.floor(+(u.searchParams.get("t")??body.t)||0));
   let e=Math.floor(+(u.searchParams.get("e")??body.e)||0);
   const raw=await idx(env,false,ctx),auth=authOf(raw),groups=catalogGroups(raw);
   const song=tokMapOf(raw).get(songId);
   if(!song||!playableItem(song))return json({error:"Song not found"},404);
   if(kidsOn(me)&&!isKidsItem(song,caOfSong(groups,song),auth))
    return json({error:"Not available in Kids mode"},403);
   if(!(e>t))return json({error:"Clip end must be after the start"},400);
   if(e-t>90)return json({error:"A clip can be at most 90 seconds"},400);
   const duration=song.duration||null;
   if(duration&&e>duration)e=duration;
   if(e<=t)return json({error:"Clip start is past the end of the song"},400);
   return json({ok:true,song:songId,t,e,duration,
    url:"/?song="+songId+"&t="+t+"&e="+e});}
  /* ---- me: data read, follow, plays, stats, plan ---- */
  if(u.pathname==="/api/me/data"&&req.method==="GET"){
   const _rawD=await idxFresh(env,ctx,4000)||await idx(env,false,ctx);
   const _fd=authOf(_rawD);
   const _ud=_fd.users.find(y=>y.id===uid)||me.user;
   let _dd=dataOf(_ud,pid);
   if(kidsOn(me))try{_dd=kidsDataView(_dd,_rawD,_fd,me);}catch(e){}
   return json({data:_dd,rev:dataRevOf(_ud,pid),profileId:pid});}
  if(u.pathname==="/api/me/followed"&&req.method==="GET"){
   let _fol=dataOf(me.user,pid).followed||[];
   if(kidsOn(me)){const _rawF=await idx(env,false,ctx);
    const _ka=new Set(catalogItems(_rawF,authOf(_rawF),me)
     .items.map(it=>it.ca.artist));
    _fol=_fol.filter(a=>_ka.has(a));}
   return json({followed:_fol});}
  if(u.pathname==="/api/me/follow"&&req.method==="POST"){
   if(rl("follow",120))return json({error:"Too many tries. Please wait a little."},429);
   const body=await bodyOf();
   const raw=await idx(env,false,ctx),groups=catalogGroups(raw);
   const artist=canonicalArtist(body.artist,artistSetOf(raw,groups));
   if(!artist)return json({error:"Singer not found"},404);
   if(kidsOn(me)&&!catalogItems(raw,authOf(raw),me)
      .items.some(it=>it.ca.artist===artist))
    return json({error:"Not available in Kids mode"},403);
   const follow=body.follow!==false;let followed=null,rev=null;
   try{await saveAuth(env,auth=>{
    const x=auth.users.find(y=>y.id===uid);if(!x)return;
    const data=JSON.parse(JSON.stringify(dataOf(x,pid)));
    const set=new Set(Array.isArray(data.followed)?data.followed:[]);
    if(follow){if(set.size>=200&&!set.has(artist))return;set.add(artist);}
    else set.delete(artist);
    data.followed=[...set];followed=data.followed;
    setDataOf(x,pid,data);rev=bumpDataRev(x,pid);});}
   catch(e){return saveErr();}
   return json({ok:true,artist,following:follow,followed,rev});}
  if(u.pathname==="/api/me/plays"&&req.method==="POST"){
   if(rl("plays",120))return json({error:"Too many tries. Please wait a little."},429);
   const body=await bodyOf();
   const events=Array.isArray(body.events)?body.events.slice(0,500):[];
   if(!events.length)return json({ok:true,counted:0});
   const raw=await idx(env,false,ctx);let out=null;
   try{await saveAuth(env,auth=>{
    const x=auth.users.find(y=>y.id===uid);if(!x)return;
    out=applyPlayEvents(auth,x,events,
     body.batchId?String(body.batchId).slice(0,80):null,raw);});}
   catch(e){return saveErr();}
   return json({ok:true,...out});}
  if(u.pathname==="/api/me/stats"&&req.method==="GET"){
   if(kidsOn(me))return json({error:"Stats are for parents",needPin:true},403);
   {const _pe=premiumErr(authOf(await idx(env,false,ctx)),"stats");if(_pe)return _pe;}
   const year=clampInt(u.searchParams.get("year"),2000,2100,new Date().getFullYear());
   const raw=await idx(env,false,ctx),groups=catalogGroups(raw),byTok=tokMapOf(raw);
   const _fst=authOf(await idxFresh(env,ctx,4000)||raw);
   const _ust=_fst.users.find(y=>y.id===uid)||me.user;
   const stats=sanitizeStats(dataOf(_ust,pid).stats||{})||{songs:{},days:[],since:null,totalSec:0};
   const ymPrefix=String(year)+"-";
   const rows=[];
   for(const[id,s]of Object.entries(stats.songs)){
    let p=0,sec=0;
    for(const[ym,c]of Object.entries(s.m||{}))
     if(ym.startsWith(ymPrefix)){p+=c.p||0;sec+=c.s||0;}
    if(!p&&!sec&&Object.keys(s.m||{}).length)continue;
    if(!Object.keys(s.m||{}).length){p=s.p;sec=s.s;}
    const song=byTok.get(id);
    rows.push({id,plays:p,seconds:sec,last:s.last,
     song:(song&&playableItem(song))?slimSongOut(song,groups,raw):null});}
   rows.sort((a,b)=>b.plays-a.plays||b.seconds-a.seconds);
   const singerMap=new Map(),albumMap=new Map();
   for(const r of rows){if(!r.song)continue;
    for(const a of r.song.artists){if(a==="YidMusic")continue;
     const cur=singerMap.get(a)||{name:a,plays:0,seconds:0};
     cur.plays+=r.plays;cur.seconds+=r.seconds;singerMap.set(a,cur);}
    if(r.song.album_key){const cur=albumMap.get(r.song.album_key)||
     {key:r.song.album_key,name:r.song.album_name,artist:r.song.artist,plays:0,seconds:0};
     cur.plays+=r.plays;cur.seconds+=r.seconds;albumMap.set(r.song.album_key,cur);}}
   const byMonth={};
   for(const s of Object.values(stats.songs))
    for(const[ym,c]of Object.entries(s.m||{}))
     if(ym.startsWith(ymPrefix)){byMonth[ym]=byMonth[ym]||{plays:0,seconds:0};
      byMonth[ym].plays+=c.p||0;byMonth[ym].seconds+=c.s||0;}
   const totalSec=rows.reduce((a,r)=>a+r.seconds,0);
   return json({year,since:stats.since,
    note:stats.since?null:"Stats start counting from when this feature shipped.",
    minutes:Math.round(totalSec/60),totalSeconds:totalSec,
    plays:rows.reduce((a,r)=>a+r.plays,0),
    activeDays:(stats.days||[]).filter(d=>d.startsWith(String(year)+"-")).length,
    topSongs:rows.slice(0,20),
    topSingers:[...singerMap.values()].sort((a,b)=>b.plays-a.plays).slice(0,20),
    topAlbums:[...albumMap.values()].sort((a,b)=>b.plays-a.plays).slice(0,20),
    byMonth});}
  if(u.pathname==="/api/me/plan"&&req.method==="GET"){
   if(kidsOn(me))return json({plan:{tier:"free"},features:{},
    premium:{available:false,note:""}});
   const auth=authOf(await idx(env,false,ctx));
   return json(planOf(auth,me.user));}
  /* ---- wedding planner ---- */
  if(u.pathname==="/api/me/wedding"&&req.method==="GET"){
   if(kidsOn(me))return json({error:"Wedding planner is for parents"},403);
   {const _pe=premiumErr(authOf(await idx(env,false,ctx)),"weddingPlanner");if(_pe)return _pe;}
   const _fw=authOf(await idxFresh(env,ctx,4000)||await idx(env,false,ctx));
   const _uw=_fw.users.find(y=>y.id===uid)||me.user;
   return json({planner:weddingOf(_uw,pid),profileId:pid});}
  if(u.pathname==="/api/me/wedding"&&req.method==="POST"){
   if(kidsOn(me))return json({error:"Wedding planner is for parents"},403);
   {const _pe=premiumErr(authOf(await idx(env,false,ctx)),"weddingPlanner");if(_pe)return _pe;}
   if(rl("wedding",60))return json({error:"Too many saves. Please wait a little."},429);
   const body=await bodyOf();
   const raw=await idx(env,false,ctx);
   const planner=sanitizeWedding(body.planner||body,raw);
   if(!planner)return json({error:"Bad wedding plan"},400);
   let out=null;
   try{await saveAuth(env,auth=>{
    const x=auth.users.find(y=>y.id===uid);if(!x)return;
    const prev=weddingOf(x,pid);
    planner.rev=(prev.rev||0)+1;planner.updated=Date.now();
    setWeddingOf(x,pid,planner);out=planner;});}
   catch(e){return saveErr();}
   return json({ok:true,planner:out});}
  if(u.pathname==="/api/me/wedding/share"&&req.method==="POST"){
   if(kidsOn(me))return json({error:"Sharing is off in Kids mode"},403);
   {const _pe=premiumErr(authOf(await idx(env,false,ctx)),"weddingPlanner");if(_pe)return _pe;}
   if(rl("share-create",20))return json({error:"Too many shares. Please wait a little."},429);
   const body=await bodyOf();
   const _freshW=authOf(await idxFresh(env,ctx,4000)||await idx(env,false,ctx));
   const _userW=_freshW.users.find(y=>y.id===uid)||me.user;
   const planner=weddingOf(_userW,pid);
   const ids=planner.parts.flatMap(p=>p.ids).slice(0,500);
   if(!ids.length)return json({error:"Add songs to the wedding first"},400);
   const token=newShareToken(),tokenHash=await shareTokenHash(env,token);
   let out=null,err=null;
   try{await saveAuth(env,auth=>{
    auth.playlists=Array.isArray(auth.playlists)?auth.playlists:[];
    const mine=auth.playlists.filter(p=>p.owner===uid);
    let entry=mine.find(p=>p.playlistId==="wedding:"+pid&&
     (!p.pid||p.pid===pid));
    if(body.private||body.visibility==="private"||body.shared===false){
     const before=auth.playlists.length;
     auth.playlists=auth.playlists.filter(p=>p!==entry);
     out={private:true,revoked:auth.playlists.length<before};return;}
    /* re-share rotates: old wedding link stops working, fresh issued */
    if(!entry){
     if(mine.length>=50){err="You have too many shared playlists (50). Revoke one first.";return;}
     entry={id:"sp"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
      owner:uid,playlistId:"wedding:"+pid,created:Date.now(),saves:0};
     auth.playlists.push(entry);}
    entry.kind="wedding";entry.pid=pid;
    entry.name=planner.title||"Wedding";entry.ids=ids;
    entry.tokenHash=tokenHash;entry.ownerName=body.showName?(me.user.name||null):null;
    entry.parts=planner.parts.map(p=>({key:p.key,name:p.name,count:p.count}));
    entry.updated=Date.now();entry.rev=(entry.rev||0)+1;
    out={shareId:entry.id,url:publicOrigin(u)+"/?pl="+token,count:ids.length};});}
   catch(e){return saveErr();}
   if(err)return json({error:err},400);
   return json({ok:true,...out});}
  /* ---- kids mode + parent PIN ---- */
  if(u.pathname==="/api/me/kids"&&req.method==="GET"){
   if(kidsOn(me))return json({kidsMode:true,
    accountKidsMode:!!me.user.kidsMode,
    profileKind:profileOf(me.user,pid).kind,hasPin:hasPin(me.user)});
   const raw=await idx(env,false,ctx),auth=authOf(raw);
   return json({kidsMode:kidsOn(me),accountKidsMode:!!me.user.kidsMode,
    profileKind:profileOf(me.user,pid).kind,hasPin:hasPin(me.user),
    kidsArtists:(auth.settings||{}).kidsArtists||[],
    markedSongs:raw.filter(x=>x.kids===1||x.kids===true).length});}
  if(u.pathname==="/api/me/kids-pin"&&req.method==="POST"){
   if(kidsOn(me))
    return json({error:"A parent must do this",needPin:true},403);
   if(rl("kids-pin",20))return json({error:"Too many tries. Please wait a little."},429);
   const body=await bodyOf();
   if(!validPin(body.pin))return json({error:"PIN must be 4 to 8 numbers"},400);
   if(hasPin(me.user)&&!(await verifyPin(me.user,body.currentPin)))
    return json({error:"Current PIN is wrong",needPin:true},403);
   const hp=await hashPw(String(body.pin));
   try{await saveAuth(env,auth=>{
    const x=auth.users.find(y=>y.id===uid);
    if(x){x.kidsPin={salt:hp.salt,hash:hp.hash};x.kidsPinAt=Date.now();}});}
   catch(e){return saveErr();}
   return json({ok:true,hasPin:true});}
  if(u.pathname==="/api/me/kids"&&req.method==="POST"){
   if(rl("kids-toggle",30))return json({error:"Too many tries. Please wait a little."},429);
   const body=await bodyOf();
   const _fk=authOf(await idxFresh(env,ctx,4000)||await idx(env,false,ctx));
   const _uk=_fk.users.find(y=>y.id===uid)||me.user;
   if(body.on){
    {const _pe=premiumErr(_fk,"kidsMode");if(_pe)return _pe;}
    let hp=null;
    if(!hasPin(_uk)){
     if(!validPin(body.pin))
      return json({error:"Set a parent PIN first so only a parent can exit Kids mode",needPin:true},400);
     hp=await hashPw(String(body.pin));}
    try{await saveAuth(env,auth=>{
     const x=auth.users.find(y=>y.id===uid);if(!x)return;
     if(hp){x.kidsPin={salt:hp.salt,hash:hp.hash};x.kidsPinAt=Date.now();}
     x.kidsMode=true;});}
    catch(e){return saveErr();}
    return json({ok:true,kidsMode:true},200,
     {"set-cookie":await sessionCookie(env,me.user,pid,true)});}
   if(profileOf(me.user,pid).kind==="kid")
    return json({error:"Switch to a parent profile with the parent PIN to exit Kids mode",needPin:true},403);
   if(hasPin(_uk)&&!(await verifyPin(_uk,body.pin)))
    return json({error:"Parent PIN is wrong",needPin:true},403);
   try{await saveAuth(env,auth=>{
    const x=auth.users.find(y=>y.id===uid);if(x)x.kidsMode=false;});}
   catch(e){return saveErr();}
   return json({ok:true,kidsMode:false},200,
    {"set-cookie":await sessionCookie(env,me.user,pid,false)});}
  /* ---- family profiles ---- */
  if(u.pathname==="/api/me/profiles"&&req.method==="GET"){
   const _fp=authOf(await idxFresh(env,ctx,4000)||await idx(env,false,ctx));
   const _up=_fp.users.find(y=>y.id===uid)||me.user;
   if(kidsOn(me))return json({profiles:[profileOf(_up,pid)],
    activeProfileId:pid,hasPin:hasPin(_up)});
   return json({profiles:profilesOf(_up),activeProfileId:pid,
    hasPin:hasPin(_up)});}
  if(u.pathname==="/api/me/profiles"&&req.method==="POST"){
   if(kidsOn(me))
    return json({error:"A parent must manage profiles",needPin:true},403);
   {const _pe=premiumErr(authOf(await idx(env,false,ctx)),"familyProfiles");if(_pe)return _pe;}
   if(rl("profiles",30))return json({error:"Too many tries. Please wait a little."},429);
   const body=await bodyOf();
   let out=null,err=null,code=400,hp=null;
   const _fpc=authOf(await idxFresh(env,ctx,4000)||await idx(env,false,ctx));
   const _upc=_fpc.users.find(y=>y.id===uid)||me.user;
   if(body.action==="create"&&body.kind==="kid"&&!hasPin(_upc)){
    if(!validPin(body.pin))
     return json({error:"Set a parent PIN first so only a parent can exit a kids profile",needPin:true},400);
    hp=await hashPw(String(body.pin));}
   try{await saveAuth(env,auth=>{
    const x=auth.users.find(y=>y.id===uid);if(!x){err="Account not found";code=404;return;}
    if(hp){x.kidsPin={salt:hp.salt,hash:hp.hash};x.kidsPinAt=Date.now();}
    let profiles=profilesOf(x);
    if(body.action==="create"){
     if(profiles.length>=6){err="At most 6 profiles";return;}
     const kind=body.kind==="kid"?"kid":"parent";
     if(kind==="kid"&&profiles.filter(p=>p.kind==="kid").length>=4){
      err="At most 4 kids profiles";return;}
     const name=noLinks(String(body.name||"")).slice(0,40);
     if(!name){err="Give the profile a name";return;}
     const p={id:"pf"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
      name,kind,color:String(body.color||"").slice(0,20)||null,created:Date.now()};
     profiles.push(p);x.profiles=profiles;out={profile:p,profiles};return;}
    if(body.action==="rename"){
     const p=profiles.find(y=>y.id===body.profileId);
     if(!p){err="Profile not found";code=404;return;}
     p.name=noLinks(String(body.name||"")).slice(0,40)||p.name;
     if(body.color!==undefined)p.color=String(body.color||"").slice(0,20)||null;
     x.profiles=profiles;out={profile:p,profiles};return;}
    if(body.action==="delete"){
     if(body.profileId==="default"){err="The main profile cannot be deleted";return;}
     if(!profiles.some(y=>y.id===body.profileId)){err="Profile not found";code=404;return;}
     profiles=profiles.filter(y=>y.id!==body.profileId);
     x.profiles=profiles;
     if(x.dataByProfile)delete x.dataByProfile[body.profileId];
     if(x.notifByProfile)delete x.notifByProfile[body.profileId];
     if(x.weddingByProfile)delete x.weddingByProfile[body.profileId];
     if(x.dataRevByProfile)delete x.dataRevByProfile[body.profileId];
     if(x.dataKeyAtByProfile)delete x.dataKeyAtByProfile[body.profileId];
     if(x.playlistTombstonesByProfile)
      delete x.playlistTombstonesByProfile[body.profileId];
     if(Array.isArray(auth.playlists))
      auth.playlists=auth.playlists.filter(sp=>
       !(sp.owner===x.id&&(sp.pid===body.profileId||
         sp.playlistId==="wedding:"+body.profileId)));
     out={profiles};return;}
    err="Bad action";});}
   catch(e){return saveErr();}
   if(err)return json({error:err},code);
   return json({ok:true,...out});}
  if(u.pathname==="/api/me/profile"&&req.method==="POST"){
   if(rl("profile-switch",30))return json({error:"Too many tries. Please wait a little."},429);
   const body=await bodyOf();
   const _fs=authOf(await idxFresh(env,ctx,4000)||await idx(env,false,ctx));
   const _us=_fs.users.find(y=>y.id===uid)||me.user;
   const target=profilesOf(_us).find(p=>p.id===body.profileId);
   if(!target)return json({error:"Profile not found"},404);
   const current=profileOf(_us,pid);
   const leavingKids=kidsOn(me)&&target.kind!=="kid";
   if(leavingKids&&hasPin(_us)&&!(await verifyPin(_us,body.pin)))
    return json({error:"Parent PIN is wrong",needPin:true},403);
   if(leavingKids&&_us.kidsMode){
    try{await saveAuth(env,auth=>{
     const x=auth.users.find(y=>y.id===uid);if(x)x.kidsMode=false;});}
    catch(e){return saveErr();}}
   const _kidsNext=target.kind==="kid";
   return json({ok:true,profile:target,kidsMode:_kidsNext},
    200,{"set-cookie":await sessionCookie(env,_us,target.id,_kidsNext)});}
  return json({error:"not found"},404);
  }catch(e){return json({error:"Please try again in a moment."},503);}
 }
 if(u.pathname.startsWith("/api/auth/")||u.pathname==="/api/me/data"||
    u.pathname==="/api/presence"||u.pathname==="/api/feedback"||u.pathname==="/api/comments"||
    u.pathname.startsWith("/api/admin/")){
   const json=(o,s=200,h={})=>Response.json(o,{status:s,headers:{"cache-control":"no-store",...h}});
   /* A Kids session with a parent PIN cannot leave Kids mode by
      signing up / signing in as someone else: parent exits with
      the PIN first, then accounts can change. */
   const kidsAccountBlock=async()=>{
    const c=await currentUser(env,req,ctx);
    return c&&kidsOn(c)&&hasPin(c.user)
     ?json({error:"Parent PIN is needed to leave Kids mode",needPin:true},403)
     :null;};
   if(u.pathname==="/api/auth/me"){
     const cur=me||await currentUser(env,req,ctx);
     const auth=cur?cur.auth:(MEM.data?authOf(MEM.data):{users:[],settings:{}});/* unauth /me must not load+parse the whole index just for allowSignup (cold-colo slow/1102); signup itself still enforces closed sign-ups */
     const _pid=cur?pidOf(cur):"default";
     let _auth2=cur?cur.auth:auth,_user2=cur?cur.user:null,_rawMe=null;
     if(cur){try{_rawMe=await idxFresh(env,ctx,3000)||await idx(env,false,ctx);
       const _fr=authOf(_rawMe);
       const _fu=(_fr.users||[]).find(y=>y.id===cur.user.id);
       if(_fu){_auth2=_fr;_user2=_fu;}}catch(e){}}
     let _dataMe=cur?dataOf(_user2,_pid):null;
     const _kidsMe=cur&&kidsOn(cur);
     if(_kidsMe){
      /* Kids reload must stay Kids and see no account surface:
         no email, no parent profiles, no bell prefs, no plan.
         If the catalog could not be read, send no library data
         at all rather than the unfiltered parent data. */
      if(_rawMe)try{_dataMe=kidsDataView(_dataMe,_rawMe,_auth2,cur);}
       catch(e){_dataMe={};}
      else _dataMe={};}
     const _pub=pubUser(cur&&cur.user);
     if(_kidsMe&&_pub)delete _pub.email;
     return json({user:_pub,
       data:_dataMe,
       dataRev:cur?dataRevOf(_user2,_pid):0,profileId:_pid,
       profile:cur?profileOf(_user2,_pid):null,
       profiles:cur?(_kidsMe?[profileOf(_user2,_pid)]:profilesOf(_user2)):[],
       kidsMode:cur?kidsOn(cur):false,
       hasKidsPin:cur?hasPin(_user2):false,
       notifPrefs:cur&&!_kidsMe?notifOf(_user2,_pid).prefs:null,
       plan:cur&&!_kidsMe?planOf(_auth2,_user2):null,
       google:!!env.GOOGLE_CLIENT_ID,
       allowSignup:(auth.settings||{}).allowSignup!==false||!auth.users.length});}
   if(u.pathname==="/api/auth/signout"&&req.method==="POST"){
     const cur=await currentUser(env,req,ctx);
     if(cur&&kidsOn(cur)&&hasPin(cur.user)){
       const _b=await req.json().catch(()=>({}));
       if(!(await verifyPin(cur.user,_b.pin)))
        return json({error:"Parent PIN is needed to sign out of Kids mode",needPin:true},403);}
     if(cur)ONLINE.delete(cur.user.id);
     return json({ok:true},200,{"set-cookie":
       "ym_session=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax"});}
   if((u.pathname==="/api/auth/signup"||u.pathname==="/api/auth/signin")&&req.method==="POST"){
     {const _kb=await kidsAccountBlock();if(_kb)return _kb;}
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
     /* Sign-in CPU (2026-12-31 QA + real listeners): idxFresh forced
        a full pinned-index download+parse on EVERY sign-in and the
        worker 1102'd intermittently ("Sign-in failed. Try again.").
        Cached/memory index first; one fresh read only when the
        account is not in it (just signed up in another colo). */
     let auth=(await authFresh(env,true).catch(()=>null))?.auth
       ||authOf(await idx(env,false,ctx));
     let user=auth.users.find(x=>x.email===email);
     if(!user&&!authStub(env)){auth=authOf(await idxFresh(env,ctx,4000));
       user=auth.users.find(x=>x.email===email);}
     if(!user||!user.hash){authRateHit(rlKey,30,900000);
       return json({error:"Email or password is wrong."},401);}
     const hp=await hashPw(pw,user.salt);
     if(hp.hash!==user.hash){authRateHit(rlKey,30,900000);
       return json({error:"Email or password is wrong."},401);}
     if(user.disabled)return json({error:"This account is closed. Ask the admin."},403);
     /* lastLogin is not worth a full index transaction per sign-in:
        at most once a day per user, in the background. */
     if(!user.lastLogin||Date.now()-user.lastLogin>86400000){
       const p=saveAuth(env,a2=>{const x=a2.users.find(y=>y.id===user.id);
         if(x)x.lastLogin=Date.now();}).catch(()=>{});
       if(ctx)ctx.waitUntil(p);}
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
     let pubOrigin=u.origin;
     try{const ref=new URL(req.headers.get("referer")||"");
       if(ref.origin===PUBLIC_ORIGIN)pubOrigin=PUBLIC_ORIGIN;}catch(e){}
     if(await kidsAccountBlock())
       return Response.redirect(pubOrigin+"/?google=failed",302);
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
     {const _kb=await kidsAccountBlock();if(_kb)return _kb;}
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
     /* Returning Google user: no index save at all (a save per sign-in
        is what 503'd sign-in when saves were failing). Only a new /
        newly-linked account, or a day-old lastLogin, writes. */
     try{
      const _ca=authOf(await idx(env,false,ctx));
      const _cx=(_ca.users||[]).find(y=>y.googleId===gu.sub);
      if(_cx&&!_cx.disabled&&_cx.emailVerified&&
         _cx.lastLogin&&Date.now()-_cx.lastLogin<86400000)made=_cx;
      else await saveAuth(env,async auth=>{
       auth.settings=auth.settings||{};
       let x=auth.users.find(y=>y.googleId===gu.sub||y.email===gu.email.toLowerCase());
       if(!x){if(auth.settings.allowSignup===false&&!isAdminEmail(gu.email)){err="New sign-ups are closed";return;}
         x={id:"u"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
            name:gu.name||gu.email.split("@")[0],email:gu.email.toLowerCase(),
            created:Date.now(),lastLogin:Date.now()};auth.users.push(x);}
       if(x.disabled){err="This account is closed";return;}
       if(!x.googleId&&!x.emailVerified){delete x.salt;delete x.hash;}
       x.googleId=gu.sub;x.emailVerified=true;x.photo=gu.picture||x.photo||null;x.lastLogin=Date.now();made=x;});
     }catch(e){return json({error:"Please try again in a moment."},503);}
     if(err||!made)return json({error:err||"Google sign-in failed"},400);
     return new Response(JSON.stringify({ok:true,user:pubUser(made)}),
       {headers:{"content-type":"application/json","set-cookie":await sessionCookie(env,made)}});}
   if(u.pathname==="/api/auth/google/callback"){
     const code=u.searchParams.get("code"),state=u.searchParams.get("state");
     const cm=(req.headers.get("cookie")||"").match(/ym_gstate=([^;]+)/);
     const pubOrigin=(state&&state.endsWith(".p"))
       ?PUBLIC_ORIGIN:u.origin;
     if(await kidsAccountBlock())
       return Response.redirect(pubOrigin+"/?google=failed",302);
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
         if(gu.name)x.name=gu.name;
         if(!x.lastLogin||Date.now()-x.lastLogin>86400000)x.lastLogin=Date.now();
         made=x;});
       if(err||!made)return Response.redirect(pubOrigin+"/?google=failed",302);
       return new Response(null,{status:302,headers:{location:pubOrigin+"/",
         "set-cookie":await sessionCookie(env,made)}});
     }catch(e){return Response.redirect(pubOrigin+"/?google=failed",302);}}
   /* everything below needs a signed-in user */
   let cur=me||await currentUser(env,req,ctx);
   if(!cur&&internal&&(u.pathname==="/api/admin/feedback"||u.pathname==="/api/admin/user"||u.pathname==="/api/admin/stats"||u.pathname==="/api/feedback"||u.pathname==="/api/admin/health"||u.pathname==="/api/admin/health/beat"||u.pathname==="/api/admin/health/check"||u.pathname==="/api/admin/backup"||u.pathname==="/api/admin/backup/verify"||u.pathname==="/api/admin/alerts"||u.pathname==="/api/admin/charts/reset"||u.pathname==="/api/admin/playlists"||u.pathname==="/api/admin/qa-cleanup"||u.pathname==="/api/admin/health"))
     cur={user:{id:"internal",name:"Admin",email:ADMIN_EMAIL,emailVerified:true},auth:null};
   if(!cur)return json({error:"sign in required"},401);
   if(u.pathname==="/api/presence"&&req.method==="POST"){
     await presenceBeat(ctx,cur.user);
     let notifUnread=0;
     try{const _raw=await idx(env,false,ctx);/* heartbeat must not force a pinned re-read */
       const _au=authOf(_raw);
       const _uu=(_au.users||[]).find(y=>y.id===cur.user.id);
       notifUnread=kidsOn(cur)?0:notificationsCached(_raw,_au,
         _uu?{...cur,user:_uu}:cur,1).unread;}catch(e){}
     return json({ok:true,notifUnread});}
   if(u.pathname==="/api/me/data"&&req.method==="POST"){
     /* Per-key merge with rev (2026-12-30): web and app used to erase
        each other's fields with whole-blob replace. Body is either
        {patch:{key:value,...},rev,profileId} or a legacy bare blob,
        treated as a patch of the keys present. Only changed keys are
        replaced; other keys survive. Play events batched in
        patch.playEvents / patch.stats.pendingPlays feed the charts. */
     const body=await req.json().catch(()=>null);
     if(!body||typeof body!=="object"||Array.isArray(body))return json({error:"bad data"},400);
     if(JSON.stringify(body).length>300000)return json({error:"too big"},413);
     if(authRateHit("me-data|"+cur.user.id+"|"+clientIp(req),120,3600000))
       return json({error:"Too many syncs. Please wait a little."},429);
     const pid=pidOf(cur);
     if(body.profileId&&body.profileId!==pid)
       return json({error:"Switch profile first, then sync"},403);
     const patch=(body.patch&&typeof body.patch==="object"&&!Array.isArray(body.patch))
       ?body.patch:body;
     const raw=await idx(env,false,ctx),groups=catalogGroups(raw);
     const{clean,dropped,playEvents,playBatchId,wedding}=
       sanitizeDataPatch(patch,raw,groups);
     if(JSON.stringify(clean).length>300000)return json({error:"too big"},413);
     /* Kids session may play/like, but may not change settings, the
        parent PIN/profiles in extra, or the wedding planner. */
     const _kidsSave=kidsOn(cur);
     if(_kidsSave){delete clean.settings;delete clean.extra;
      const _okIds=new Set(catalogItems(raw,authOf(raw),cur)
       .items.map(it=>it.id));
      for(const k of["liked","disliked","history","recent","savedLib",
          "notInterested","downloads"])
       if(Array.isArray(clean[k]))
        clean[k]=clean[k].filter(id=>_okIds.has(id));
      if(Array.isArray(clean.playlists))
       clean.playlists=clean.playlists.map(pl=>
        ({...pl,ids:(pl.ids||[]).filter(id=>_okIds.has(id))}));}
     let rev=null,conflict=false,plays=null,planner=null;
     const applied=[];
     try{await saveAuth(env,auth=>{
       const x=auth.users.find(y=>y.id===cur.user.id);if(!x)return;
       const serverRev=dataRevOf(x,pid);
       const exactRev=typeof body.rev==="number"&&body.rev===serverRev;
       if(typeof body.rev==="number"&&!exactRev)conflict=true;
       const data=Object.assign({},dataOf(x,pid));
       const now=Date.now();
       const keyAt=pid==="default"
         ?(x.dataKeyAt=x.dataKeyAt||{})
         :((x.dataKeyAtByProfile=x.dataKeyAtByProfile||{})[pid]=
            x.dataKeyAtByProfile[pid]||{});
       const eq=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
       for(const k of Object.keys(clean)){
        let val=clean[k];
        if((k==="history"||k==="recent")&&!exactRev&&
           Array.isArray(data[k])&&data[k].length&&
           Array.isArray(val)&&val.length)
         /* stale/full-blob sync must not erase newer history;
            an explicit clear (empty list) still clears */
         val=[...new Set([...val,...data[k]])].slice(0,500);
        if(k==="settings"&&data.settings)
         /* a client missing a key (theme/quality/carAuto) must not
            erase the saved one */
         val={...data.settings,...val};
        if(k==="extra"&&data.extra){
         const prev=data.extra;
         val={...prev,...val};
         /* a fresh phone with no PIN/profiles/plans yet must not
            erase the saved ones */
         for(const pk of["kidsPinHash","parentPinHash"])
          if(!val[pk]&&prev[pk])val[pk]=prev[pk];
         for(const ak of["profiles","weddingPlans","savedAlbums",
             "savedWeddings","sharedWithMe"])
          if((!Array.isArray(val[ak])||!val[ak].length||
              (ak==="profiles"&&val[ak].length<=1&&
               Array.isArray(prev[ak])&&prev[ak].length>1))&&
             Array.isArray(prev[ak])&&prev[ak].length)
           val[ak]=prev[ak];
         if(prev.kidsOn&&!val.kidsOn&&x.kidsMode)val.kidsOn=true;}
        if(k==="playlists"&&Array.isArray(val)){
         const prevList=Array.isArray(data.playlists)?data.playlists:[];
         /* The playlists key is always the client's full list, so a
            server playlist absent from it was deleted there: record
            a tombstone. A stale phone syncing the deleted playlist
            back is filtered by the tombstone (60s grace keeps Undo
            working; an edit after the delete revives it). */
         const inIds=new Set(val.map(pl=>pl.id));
         /* tombstones are per profile: deleting a playlist in one
            profile must not delete a same-id playlist in another */
         x.playlistTombstonesByProfile=x.playlistTombstonesByProfile||{};
         if(pid==="default"&&x.playlistTombstones&&
            !x.playlistTombstonesByProfile.default)
          x.playlistTombstonesByProfile.default=x.playlistTombstones;
         x.playlistTombstones=x.playlistTombstonesByProfile[pid]=
          x.playlistTombstonesByProfile[pid]||{};
         for(const pl of prevList)if(!inIds.has(pl.id)&&
             !x.playlistTombstones[pl.id])
          x.playlistTombstones[pl.id]={at:now,pUpdated:pl.updated||0};
         const tomb2=x.playlistTombstones;
         val=val.filter(pl=>{const t=tomb2[pl.id];
          if(!t)return true;
          if(now-(t.at||0)<60000||(pl.updated||0)>(t.pUpdated||0)){
           delete tomb2[pl.id];return true;}
          return false;});
         {const _tk=Object.keys(tomb2);
          if(_tk.length>200){_tk.sort((a,b)=>(tomb2[a].at||0)-(tomb2[b].at||0));
           for(const k of _tk.slice(0,_tk.length-200))delete tomb2[k];}}
         /* deleting a playlist revokes its share link */
         if(Array.isArray(auth.playlists)){
          const keep=new Set(val.map(pl=>pl.id));
          auth.playlists=auth.playlists.filter(sp=>
           !(sp.owner===x.id&&sp.playlistId&&(!sp.pid||sp.pid===pid)&&
             prevList.some(pl=>pl.id===sp.playlistId)&&
             !keep.has(sp.playlistId)));}
        }
        if(eq(data[k],val))continue;/* unchanged: no rev/timestamp bump */
        data[k]=val;keyAt[k]=now;applied.push(k);}
       /* mirror the app PIN hash server-side for enforcement */
       const _pinHash=data.extra&&
         (data.extra.parentPinHash||data.extra.kidsPinHash);
       if(_pinHash&&x.kidsPinClientHash!==_pinHash){
        x.kidsPinClientHash=_pinHash;
        if(!applied.includes("extra"))applied.push("extra");}
       if(applied.length){setDataOf(x,pid,data);x.dataAt=now;
        rev=bumpDataRev(x,pid);}
       else rev=serverRev;
       if(wedding&&!_kidsSave){
         planner=sanitizeWedding(wedding,raw);
         if(planner&&(!eq(planner.parts,weddingOf(x,pid).parts)||
             planner.title!==weddingOf(x,pid).title||
             planner.date!==weddingOf(x,pid).date)){
          planner.rev=(weddingOf(x,pid).rev||0)+1;
          planner.updated=now;setWeddingOf(x,pid,planner);
          if(!applied.length)rev=bumpDataRev(x,pid);}}
       if(playEvents&&playEvents.length)
         plays=applyPlayEvents(auth,x,playEvents,playBatchId,raw);});}
     catch(e){return json({error:"Please try again in a moment."},503);}
     return json({ok:true,rev,profileId:pid,conflict,
       applied,dropped,plays,
       weddingPlanner:planner||undefined});}
   if(u.pathname==="/api/feedback"&&req.method==="POST"){
     if(kidsOn(cur))return json({error:"Feedback is for parents"},403);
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
     if(kidsOn(cur))return json({error:"Comments are off in Kids mode"},403);
     {const _ca=authOf(await idx(env,false,ctx));
      if(!canUse(_ca,cur.user,"comments"))
       return json({error:"This is a premium feature",premium:true,
        feature:"comments"},403);}
     if(req.method==="GET"){
       const song=String(u.searchParams.get("song")||"").slice(0,80);
       const sort=u.searchParams.get("sort")==="top"?"top":"new";
       const limit=clampInt(u.searchParams.get("limit"),1,200,100);
       const offset=clampInt(u.searchParams.get("offset"),0,100000,0);
       const auth=authOf(await idxFresh(env,ctx,4000)||await idx(env,false,ctx));
       const all=(auth.comments||[]).filter(x=>x.song===song);
       const replyCount=new Map();
       for(const x of all)if(x.parentId)
         replyCount.set(x.parentId,(replyCount.get(x.parentId)||0)+1);
       const sorted=[...all].sort(sort==="top"
         ?(a,b)=>((b.likes||[]).length-(a.likes||[]).length)||((b.at||0)-(a.at||0))
         :(a,b)=>(b.at||0)-(a.at||0));
       const _uids=new Set((auth.users||[]).map(y=>y.id));
       const items=sorted.slice(offset,offset+limit).map(x=>({
         id:x.id,name:x.name,text:x.text,at:x.at,parentId:x.parentId||null,
         likes:(x.likes||[]).filter(id=>_uids.has(id)).length,likedByMe:(x.likes||[]).includes(cur.user.id),
         replies:replyCount.get(x.id)||0,
         mine:x.uid===cur.user.id}));
       const sl=(auth.songLikes||{})[song]||{users:[]};
       return json({items,total:all.length,
         songLikes:{count:(sl.users||[]).filter(id=>_uids.has(id)).length,
           likedByMe:(sl.users||[]).includes(cur.user.id)}});}
     if(req.method==="POST"){
       if(authRateHit("comments|"+cur.user.id+"|"+clientIp(req),120,3600000))
         return json({error:"Too many comments. Please wait a little."},429);
       const body=await req.json().catch(()=>({}));
       const raw=await idx(env,false,ctx),byTok=tokMapOf(raw);
       let made=null,err=null,code=400,result=null;
       try{await saveAuth(env,auth=>{
         auth.comments=Array.isArray(auth.comments)?auth.comments:[];
         if(body.action==="delete"){
           const x=auth.comments.find(y=>y.id===body.id);
           if(!x){err="Comment not found";code=404;return;}
           if(x.uid!==cur.user.id&&!isVerifiedAdmin(cur.user)){
             err="You can only delete your own comment";code=403;return;}
           auth.comments=auth.comments.filter(y=>y.id!==x.id&&y.parentId!==x.id);return;}
         if(body.action==="like"){
           const x=auth.comments.find(y=>y.id===body.id);
           if(!x){err="Comment not found";code=404;return;}
           x.likes=Array.isArray(x.likes)?x.likes:[];
           const want=body.like!==undefined?!!body.like:!x.likes.includes(cur.user.id);
           x.likes=want?[...new Set([...x.likes,cur.user.id])]
             :x.likes.filter(id=>id!==cur.user.id);
           result={id:x.id,likes:x.likes.length,likedByMe:want};return;}
         if(body.action==="songLike"){
           const song=String(body.song||"").slice(0,80);
           const s=byTok.get(song);
           if(!s||!playableItem(s)){err="Song not found";code=404;return;}
           auth.songLikes=(auth.songLikes&&typeof auth.songLikes==="object")?auth.songLikes:{};
           const entry=auth.songLikes[song]||{users:[]};
           entry.users=Array.isArray(entry.users)?entry.users:[];
           const want=body.like!==undefined?!!body.like:!entry.users.includes(cur.user.id);
           entry.users=want?[...new Set([...entry.users,cur.user.id])]
             :entry.users.filter(id=>id!==cur.user.id);
           auth.songLikes[song]=entry;
           result={song,count:entry.users.length,likedByMe:want};return;}
         const song=String(body.song||"").slice(0,80);
         const text=noLinks(String(body.text||"").trim()).slice(0,300);
         if(!song||text.length<1){err="Write a comment first";return;}
         const s=byTok.get(song);
         if(!s||!playableItem(s)){err="Song not found";code=404;return;}
         let parentId=null;
         if(body.parentId){
           const parent=auth.comments.find(y=>y.id===body.parentId&&y.song===song);
           if(!parent){err="Comment not found";code=404;return;}
           parentId=parent.parentId||parent.id;}
         const now=Date.now(),mine=auth.comments.filter(x=>x.uid===cur.user.id);
         if(mine.some(x=>now-(x.at||0)<600000&&x.text===text&&x.song===song)){
           err="You already wrote that";code=429;return;}
         if(mine.filter(x=>now-(x.at||0)<3600000).length>=30){
           err="Too many comments. Please wait a little.";code=429;return;}
         made={id:"cm"+now.toString(36)+Math.random().toString(36).slice(2,8),
           song,uid:cur.user.id,name:cur.user.name,text,at:now,parentId,likes:[]};
         auth.comments.unshift(made);
         auth.comments=auth.comments.slice(0,20000);});}
       catch(e){return json({error:"Please try again in a moment."},503);}
       if(err)return json({error:err},code);
       return json({ok:true,id:made?made.id:null,comment:made?{
         id:made.id,name:made.name,text:made.text,at:made.at,
         parentId:made.parentId,likes:0,likedByMe:false,replies:0,mine:true}:null,
         result});}
     return json({error:"not found"},404);}
   if(u.pathname.startsWith("/api/admin/")){
     if(!isVerifiedAdmin(cur.user))return json({error:"admin only"},403);
     if(u.pathname==="/api/admin/stats"){try{
       /* 2027-01-01 owner screenshot: this handler 1102'd on cold
          isolates (unused full-list filter + recounting the whole
          catalog), and Cloudflare's HTML error page reached the
          client as "Unexpected token '<' ... DOCTYPE". One pass
          for the health counts, reuse the status counts when fresh,
          and always answer JSON. */
       const list=await idx(env,false,ctx);
       const auth=authOf(list),users=auth.users,now=Date.now();
       const online=await presenceList();
       let kidsMarked=0,brokenHidden=0,bigQueue=0,healthReport=null;
       for(const x of list){
         if(x.kids===1||x.kids===true)kidsMarked++;
         if(x.id==="__health__")healthReport=x.report||null;
         if(!isLyrics(x)){
           if((x.video||x.file_id)&&isBroken(x))brokenHidden++;
           if((x.size||0)>20971520)bigQueue++;}}
       const music=(STATUSMEM&&STATUSMEM.counts&&now-STATUSMEM.at<120000)
         ?STATUSMEM.counts:realCounts(list);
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
         additions:{sharedPlaylists:(auth.playlists||[]).length,
           comments:(auth.comments||[]).length,
           songLikes:Object.values(auth.songLikes||{})
             .reduce((a,v)=>a+((v.users||[]).length),0),
           chartsTotalPlays:Object.values(auth.charts||{})
             .reduce((a,c)=>a+(c.p||0),0),
           kidsMarked,
           profiles:users.reduce((a,x)=>a+profilesOf(x).length,0),
           plans:{free:users.filter(x=>!(x.plan&&x.plan.tier==="premium")).length,
             premium:users.filter(x=>x.plan&&x.plan.tier==="premium").length},
           features:featuresOf(auth),
           premiumEnabled:!!(auth.settings||{}).premiumEnabled,
           alertsOpen:(auth.alerts||[]).filter(a=>!a.ack).length,
           followedTop:Object.entries(users.reduce((m,x)=>{
             for(const a of((x.data||{}).followed||[]))m[a]=(m[a]||0)+1;return m;},{}))
             .map(([name,count])=>({name,count}))
             .sort((a,b)=>b.count-a.count).slice(0,20)},
         music,
         health:{brokenHidden,bigQueue,
          indexTotal:list.length,
          report:healthReport}});
       }catch(e){return json({error:"Please try again in a moment."},503);}}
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
         if(body.autoService!==undefined)auth.settings.autoService=!!body.autoService;
         if(Array.isArray(body.kidsArtists))
           auth.settings.kidsArtists=body.kidsArtists.slice(0,200).map(String);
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
     if(u.pathname==="/api/admin/qa-cleanup"&&req.method==="POST"){
       /* QA/test accounts only, dry-run unless confirm:true.
          Matches test domains and qa-/test- local parts; never the
          owner/admin, never the caller, never a real-looking
          account. Returns counts only, no email list. */
       const body=await req.json().catch(()=>({}));
       const isQa=x=>{
        const em=String(x.email||"").toLowerCase();
        if(!em||isAdminEmail(em)||x.id===cur.user.id||isVerifiedAdmin(x))
         return false;
        const at=em.lastIndexOf("@");if(at<1)return false;
        const local=em.slice(0,at),domain=em.slice(at+1);
        return domain.endsWith(".test")||
         ["example.com","example.org","example.net"].includes(domain)||
         /^(qa|test|backend-test|curl-test)([-_+.].*)?$/.test(local);};
       let out=null;
       try{await saveAuth(env,auth=>{
        const qa=(auth.users||[]).filter(isQa);
        out={dryRun:body.confirm!==true,count:qa.length,
         domains:[...new Set(qa.map(x=>
          String(x.email).split("@").pop().toLowerCase()))].slice(0,20)};
        if(body.confirm!==true)return;
        const ids=new Set(qa.map(x=>x.id));
        auth.users=auth.users.filter(x=>!ids.has(x.id));
        auth.comments=(auth.comments||[]).filter(x=>!ids.has(x.uid));
        auth.feedback=(auth.feedback||[]).filter(x=>!ids.has(x.uid));
        auth.playlists=(auth.playlists||[])
         .filter(x=>!ids.has(x.owner));
        for(const k of Object.keys(auth.songLikes||{})){
         const e=auth.songLikes[k];
         if(e&&Array.isArray(e.users))
          e.users=e.users.filter(id=>!ids.has(id));}
        out.deleted=qa.length;},
        {allowShrink:body.confirm===true});}
       catch(e){return json({error:"Please try again in a moment."},503);}
       return json({ok:true,...out});}
     if(u.pathname==="/api/admin/kids"&&req.method==="GET"){
       const raw=await idx(env,false,ctx),auth=authOf(raw),groups=catalogGroups(raw);
       const marked=raw.filter(x=>(x.kids===1||x.kids===true)&&playableItem(x));
       const byArtist=new Map();
       for(const x of marked){const a=caOfSong(groups,x).artist;
        if(a)byArtist.set(a,(byArtist.get(a)||0)+1);}
       return json({markedSongs:marked.length,
        kidsArtists:(auth.settings||{}).kidsArtists||[],
        artists:[...byArtist.entries()].map(([name,count])=>({name,count}))
         .sort((a,b)=>b.count-a.count).slice(0,100),
        sample:marked.slice(0,50).map(x=>slimSongOut(x,groups,raw))});}
     if(u.pathname==="/api/admin/kids"&&req.method==="POST"){
       const body=await req.json().catch(()=>({}));
       const kids=body.kids!==false;
       const raw=await idx(env,false,ctx),groups=catalogGroups(raw);
       const targetIds=new Set();
       if(Array.isArray(body.ids)){
        const byTok=tokMapOf(raw);
        for(const id of body.ids.slice(0,500)){
         const s=byTok.get(id)||raw.find(x=>x.id===id);
         if(s)targetIds.add(s.id);}}
       if(body.artist){
        const artist=canonicalArtist(body.artist,artistSetOf(raw,groups));
        if(!artist)return json({error:"Singer not found"},404);
        for(const x of raw)if(playableItem(x)&&caOfSong(groups,x).artist===artist)
         targetIds.add(x.id);}
       if(body.album_key){
        const g=groups.albums.find(a=>a.key===body.album_key);
        if(!g)return json({error:"Album not found"},404);
        for(const x of g.list)targetIds.add(x.id);}
       if(!targetIds.size)return json({error:"Nothing to mark"},400);
       if(targetIds.size>5000)return json({error:"Too many songs in one marking (max 5000)"},400);
       let marked=0;
       try{await transactIndex(env,async cur=>{
        for(const x of cur)if(targetIds.has(x.id)){
         if(kids)x.kids=1;else delete x.kids;marked++;}
        const ai=cur.findIndex(x=>x.id===AUTH_ID);
        if(ai>=0){const a=cur[ai].auth;
         a.audit=Array.isArray(a.audit)?a.audit:[];
         a.audit.unshift({type:"kids",kids,count:marked,at:Date.now(),
          by:"admin"});
         a.audit=a.audit.slice(0,200);}
        return{data:cur};});}
       catch(e){return json({error:"Please try again in a moment."},503);}
       return json({ok:true,kids,marked});}
     if(u.pathname==="/api/admin/kids-artists"&&req.method==="POST"){
       const body=await req.json().catch(()=>({}));
       const raw=await idx(env,false,ctx),groups=catalogGroups(raw);
       const set=artistSetOf(raw,groups),ok=[],bad=[];
       for(const n of(Array.isArray(body.artists)?body.artists:[]).slice(0,200)){
        const c=canonicalArtist(n,set);
        if(c){if(!ok.includes(c))ok.push(c);}else bad.push(String(n).slice(0,80));}
       try{await saveAuth(env,auth=>{
        auth.settings=auth.settings||{};auth.settings.kidsArtists=ok;});}
       catch(e){return json({error:"Please try again in a moment."},503);}
       return json({ok:true,kidsArtists:ok,unknown:bad});}
     if(u.pathname==="/api/admin/features"&&req.method==="POST"){
       const body=await req.json().catch(()=>({}));
       let out=null;
       try{await saveAuth(env,auth=>{
        auth.settings=auth.settings||{};
        if(body.features&&typeof body.features==="object"){
         const f=Object.assign({},auth.settings.features||{});
         for(const[k,v]of Object.entries(body.features))
          if(/^[a-zA-Z]{2,40}$/.test(k)&&(v==="free"||v==="premium"))f[k]=v;
         auth.settings.features=f;}
        if(body.premiumEnabled!==undefined)
         auth.settings.premiumEnabled=!!body.premiumEnabled;
        if(body.autoService!==undefined)auth.settings.autoService=!!body.autoService;
        if(body.moodKeywords&&typeof body.moodKeywords==="object")
         auth.settings.moodKeywords=body.moodKeywords;
        out={features:featuresOf(auth),
         premiumEnabled:!!auth.settings.premiumEnabled,
         autoService:!!auth.settings.autoService};});}
       catch(e){return json({error:"Please try again in a moment."},503);}
       return json({ok:true,...out,note:"Prepare only: no prices, no charging."});}
     if(u.pathname==="/api/admin/comments"&&req.method==="GET"){
       const auth=authOf(await idxFresh(env,ctx,4000));
       const limit=clampInt(u.searchParams.get("limit"),1,500,100);
       const items=[...(auth.comments||[])].sort((a,b)=>(b.at||0)-(a.at||0))
        .slice(0,limit).map(x=>({id:x.id,song:x.song,name:x.name,text:x.text,
         at:x.at,parentId:x.parentId||null,likes:(x.likes||[]).length}));
       return json({items,total:(auth.comments||[]).length});}
     if(u.pathname==="/api/admin/comments"&&req.method==="POST"){
       const body=await req.json().catch(()=>({}));let removed=0,err=null;
       try{await saveAuth(env,auth=>{
        auth.comments=Array.isArray(auth.comments)?auth.comments:[];
        if(body.action==="delete"&&body.id){
         const before=auth.comments.length;
         auth.comments=auth.comments.filter(x=>x.id!==body.id&&x.parentId!==body.id);
         removed=before-auth.comments.length;}
        else if(body.action==="deleteSong"&&body.song){
         const before=auth.comments.length;
         auth.comments=auth.comments.filter(x=>x.song!==body.song);
         removed=before-auth.comments.length;}
        else err="bad action";});}
       catch(e){return json({error:"Please try again in a moment."},503);}
       if(err)return json({error:err},400);
       return json({ok:true,removed});}
     if(u.pathname==="/api/admin/health"&&req.method==="GET"){
       const raw=await idx(env,false,ctx),auth=authOf(raw),groups=catalogGroups(raw);
       const now=Date.now();
       const playable=raw.filter(playableItem);
       const lastNew=[...playable].filter(x=>x.added)
        .sort((a,b)=>b.added-a.added)[0]||null;
       const broken=raw.filter(x=>x.id!==AUTH_ID&&(x.broken||
        (!x.video&&(x.size||0)>20971520&&x.file_id)));
       const health=auth.health||{sources:{}};
       const sources=Object.entries(health.sources||{}).map(([name,s])=>({
        name,at:s.at||null,ageMs:s.at?now-s.at:null,state:s.state||"unknown",
        error:s.error||null,counts:s.counts||null,
        channels:s.channels||null,
        stale:!s.at||now-s.at>(s.staleAfterMs||45*60000)}));
       const reasons=[];
       for(const s of sources){
        if(s.state==="error"||s.state==="stopped")reasons.push(s.name+" reported "+s.state);
        else if(s.stale)reasons.push(s.name+" heartbeat is stale");}
       if(!sources.length)reasons.push("No copier/upload heartbeat received yet");
       for(const r of healthReasons(env,STATUSMEM&&STATUSMEM.at))
        if(!reasons.includes(r))reasons.push(r);
       let lastBackupAt=null;
       try{const c=await caches.default.match("https://yidmusic-index.internal/last-backup");
        if(c)lastBackupAt=+(await c.text())||null;}catch(e){}
       const online=await presenceList();
       return json({status:reasons.length?"warn":"ok",reasons,now,build:BUILD_AT,
        counts:realCounts(raw),
        users:{total:(auth.users||[]).length,onlineNow:online.length},
        feedbackNew:(auth.feedback||[]).filter(x=>x.status!=="done").length,
        comments:(auth.comments||[]).length,
        sharedPlaylists:(auth.playlists||[]).length,
        kidsMarked:raw.filter(x=>x.kids===1||x.kids===true).length,
        charts:{songs:Object.keys(auth.charts||{}).length,
         totalPlays:Object.values(auth.charts||{}).reduce((a,c)=>a+(c.p||0),0)},
        lastNew:lastNew?{at:lastNew.added,ageMs:now-lastNew.added,
         song:slimSongOut(lastNew,groups,raw)}:null,
        broken:{count:broken.length,
         sample:broken.slice(0,20).map(x=>({id:tok(x.id),
          title:cleanTitleArtist(x).title,size:x.size||null}))},
        storage:{kv:false,d1:false,index:"pinned document in private library",
         lastBackupAt,backupEveryMs:3600000},
        sources,
        alerts:(auth.alerts||[]).filter(a=>!a.ack).slice(0,20),
        alertChannels:{admin:true,feedback:true,
         email:!!(env.RESEND_API_KEY&&env.ALERT_EMAIL),
         webhook:!!env.ALERT_WEBHOOK_URL}});}
     if(u.pathname==="/api/admin/health/beat"&&req.method==="POST"){
       const body=await req.json().catch(()=>({}));
       const source=String(body.source||"copier").slice(0,40);
       const state=["ok","error","stopped"].includes(body.state)?body.state:"ok";
       const channels={};
       if(body.channels&&typeof body.channels==="object")
        for(const[name,c]of Object.entries(body.channels).slice(0,50))
         channels[String(name).slice(0,60)]={
          at:clampInt(c&&c.at,0,4102444800000,Date.now()),
          state:String((c&&c.state)||"ok").slice(0,20),
          error:c&&c.error?String(c.error).slice(0,300):null,
          lastNewAt:clampInt(c&&c.lastNewAt,0,4102444800000,0)||null};
       let alert=null;
       try{await saveAuth(env,auth=>{
        auth.health=auth.health||{sources:{}};
        auth.health.sources=auth.health.sources||{};
        auth.health.sources[source]={at:Date.now(),state,
         error:body.error?String(body.error).slice(0,500):null,
         counts:(body.counts&&typeof body.counts==="object")?body.counts:null,
         channels,staleAfterMs:clampInt(body.staleAfterMs,60000,86400000,45*60000)};
        auth.health.updated=Date.now();
        if(state!=="ok"&&alertDecision(auth,"health:"+source+":"+state,
          source+" "+state,body.error||""))
         alert={title:source+" "+state,detail:String(body.error||"")};
        for(const[name,c]of Object.entries(channels))
         if((c.state==="error"||c.state==="stopped")&&
            alertDecision(auth,"channel:"+name+":"+c.state,
             "Channel "+name+" "+c.state,c.error||""))
          alert={title:"Channel "+name+" "+c.state,detail:c.error||""};});}
       catch(e){return json({error:"Please try again in a moment."},503);}
       let channelsSent=null;
       if(alert)channelsSent=await sendExternalAlert(env,alert.title,alert.detail);
       return json({ok:true,alerted:!!alert,channelsSent});}
     if(u.pathname==="/api/admin/health/check"&&req.method==="POST"){
       const raw=await idx(env,false,ctx),auth=authOf(raw);
       const now=Date.now(),stale=[];
       for(const[name,s]of Object.entries((auth.health||{}).sources||{}))
        if(!s.at||now-s.at>(s.staleAfterMs||45*60000))stale.push(name);
       let alert=null;
       if(stale.length){
        try{await saveAuth(env,a2=>{
         for(const name of stale)
          if(alertDecision(a2,"health-stale:"+name,name+" stopped reporting",
           "No heartbeat for over "+Math.round(((a2.health.sources[name]||{}).staleAfterMs||45*60000)/60000)+" minutes"))
           alert={title:name+" stopped reporting",detail:""};});}
        catch(e){return json({error:"Please try again in a moment."},503);}
        if(alert)await sendExternalAlert(env,alert.title,alert.detail);}
       return json({ok:true,stale,alerted:!!alert});}
     if(u.pathname==="/api/admin/playlists"&&req.method==="GET"){
       const auth=authOf(await idxFresh(env,ctx,4000));
       return json({items:(auth.playlists||[]).map(x=>({shareId:x.id,name:x.name,
         count:(x.ids||[]).length,updated:x.updated||null,saves:x.saves||0,
         kind:x.kind||"playlist"}))});}
     if(u.pathname==="/api/admin/playlists"&&req.method==="POST"){
       const body=await req.json().catch(()=>({}));let removed=0;
       try{await saveAuth(env,auth=>{
         const before=(auth.playlists||[]).length;
         auth.playlists=(auth.playlists||[]).filter(x=>x.id!==body.shareId);
         removed=before-auth.playlists.length;});}
       catch(e){return json({error:"Please try again in a moment."},503);}
       return json({ok:true,removed});}
     if(u.pathname==="/api/admin/charts/reset"&&req.method==="POST"){
       const body=await req.json().catch(()=>({}));
       try{await saveAuth(env,auth=>{
         if(body.song&&auth.charts)delete auth.charts[body.song];
         else if(body.all)auth.charts={};});}
       catch(e){return json({error:"Please try again in a moment."},503);}
       return json({ok:true});}
     if(u.pathname==="/api/admin/health"&&req.method==="POST"){
       const body=await req.json().catch(()=>({}));
       if(body.action!=="forget"||!body.source)return json({error:"bad action"},400);
       try{await saveAuth(env,auth=>{
         if(auth.health&&auth.health.sources)delete auth.health.sources[body.source];});}
       catch(e){return json({error:"Please try again in a moment."},503);}
       return json({ok:true});}
     if(u.pathname==="/api/admin/alerts"&&req.method==="GET"){
       const auth=authOf(await idxFresh(env,ctx,4000));
       return json({items:(auth.alerts||[]).slice(0,100)});}
     if(u.pathname==="/api/admin/alerts"&&req.method==="POST"){
       const body=await req.json().catch(()=>({}));
       try{await saveAuth(env,auth=>{
        for(const a of auth.alerts||[])
         if(body.all||a.id===body.id)a.ack=true;});}
       catch(e){return json({error:"Please try again in a moment."},503);}
       return json({ok:true});}
     if(u.pathname==="/api/admin/backup"&&req.method==="GET"){
       let lastBackupAt=null;
       try{const c=await caches.default.match("https://yidmusic-index.internal/last-backup");
        if(c)lastBackupAt=+(await c.text())||null;}catch(e){}
       return json({lastBackupAt,backupEveryMs:3600000,
        note:"An unpinned backup copy of the index is saved about once an hour. Every save also leaves its document in the library history.",
        restore:{automated:false,
         steps:["Open the private library and find the newest YIDMUSIC_INDEX_BACKUP document.",
          "Check its date is the restore point you want.",
          "Pin that document (replacing the current pin) only if the current index is damaged.",
          "Then open Admin health and verify counts, users and last new song."]}});}
     if(u.pathname==="/api/admin/backup/verify"&&req.method==="POST"){
       try{
        const pinned=await readPinnedStrict(env);
        const data=pinned.data,auth=authOf(data),counts=realCounts(data);
        const ok=counts.total>500&&(auth.users||[]).length>0;
        return json({ok,counts,users:(auth.users||[]).length,
         feedback:(auth.feedback||[]).length,comments:(auth.comments||[]).length,
         sharedPlaylists:(auth.playlists||[]).length,
         note:ok?"Pinned index reads clean and counts look sane."
          :"Pinned index read, but counts look wrong. Do not overwrite it."});}
       catch(e){return json({ok:false,
        error:"Pinned index could not be read. Nothing was changed."},503);}}
     if(u.pathname==="/api/admin/backup/run"&&req.method==="POST"){
       const raw=await idx(env,false,ctx);
       await maybeBackup(env,raw.filter(x=>true),ctx,true);
       return json({ok:true,note:"Backup snapshot requested."});}
     return json({error:"not found"},404);}
   return json({error:"not found"},404);
 }
 if(u.pathname==="/icon.svg"){return new Response(ICON,{headers:{"content-type":"image/svg+xml","cache-control":"public,max-age=86400"}});}
 if(u.pathname==="/sw.js"){return new Response(SW,{headers:{"content-type":"application/javascript","cache-control":"no-cache"}});}
 if(u.pathname.startsWith("/api/cover/")){
   if(kidsOn(me)){const _cid=safeDec(u.pathname.slice(11));
     const _craw=await idx(env,false,ctx);
     const _cs=tokMapOf(_craw).get(_cid);
     if(!_cs||!isKidsItem(_cs,cleanTitleArtist(_cs),authOf(_craw)))
      return new Response(await coverPNG(null,_cid),{headers:{
       "content-type":"image/png","x-cover-kind":"placeholder",
       "cache-control":"no-store"}});}
   /* canonical v11 cache key: v10 edge entries may hold a singer /
      other-song picture served under this song's cover URL; the
      own-cover-only resolver must never be masked by them */
   const _ownOnly=u.searchParams.get("own")==="1";
   const _svg=(req.headers.get("accept")||"").includes("image/svg");
   const _ck=new Request(u.origin+u.pathname+"?v=12"+(_ownOnly?"&own=1":"")+(_svg?"&svg=1":""));
   try{const hit=await caches.default.match(_ck);if(hit)return hit;}catch(e){}
   const id=safeDec(u.pathname.slice(11));
   const {song,list}=await findSongList(env,id,ctx);
   const ci=song?coverIndex(list):null;
   const res=song&&ci?ci.resolve.get(song.id):null;
   const kind=res?res.kind:(song&&ownCover(song)?"own":"placeholder");
   const serve=async resp=>{if(!resp)return null;
     if(ctx)ctx.waitUntil(caches.default.put(_ck,resp.clone()).catch(()=>{}));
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
   /* resolved rung first; if that picture fails to load, fall through
      the remaining rungs instead of straight to placeholder */
   let r=null;
   if(res&&res.song&&!(_ownOnly&&kind!=="own"))r=await tryOwn(res.song);
   if(!r&&song&&kind!=="own")r=await tryOwn(song);
   /* A song/group that HAS a real cover is never shown another
      picture because one fetch hiccuped: retry its own cover once,
      then a no-store placeholder so the next load tries again --
      never the singer photo, never a cached replacement. */
   const hasReal=kind==="own"||kind==="album"||kind==="wedding";
   if(!r&&hasReal&&res&&res.song)r=await tryOwn(res.song);
   /* no singer-photo fallback here: placeholder, never another
      item's picture (artist pictures: /api/artist-img only) */
   if(r)return serve(r);
   /* Placeholder with the song's own initials+name (browser SVG);
      native loaders get the distinct-hue PNG. Never another
      item's picture. */
   if(_svg&&song&&!hasReal){const _ca=cleanTitleArtist(song);
     return new Response(coverSVG({artist:_ca.artist,title:_ca.title},id),
      {headers:{"content-type":"image/svg+xml","x-cover-kind":"placeholder",
       "cache-control":"public,max-age=3600"}});}
   return new Response(await coverPNG(song,id),{headers:{
     "content-type":"image/png","x-cover-kind":"placeholder",
     "cache-control":hasReal?"no-store":"public,max-age=3600"}});}
 if(u.pathname.startsWith("/api/artist-img/")){
   if(kidsOn(me)){const _aid=safeDec(u.pathname.slice(16));
     const _araw=await idx(env,false,ctx),_aauth=authOf(_araw);
     let _aok=false;
     if(_aid.startsWith("dir")){artistDir();
      const _da=_DIRBYID.get(_aid.slice(3));
      _aok=!!(_da&&((_aauth.settings||{}).kidsArtists||[])
       .includes(_da.name));}
     else{const _as=tokMapOf(_araw).get(_aid);
      _aok=!!(_as&&isKidsItem(_as,cleanTitleArtist(_as),_aauth));}
     if(!_aok)return new Response(await coverPNG(null,_aid),{headers:{
      "content-type":"image/png","x-cover-kind":"placeholder",
      "cache-control":"no-store"}});}
   try{const hit=await caches.default.match(req);if(hit)return hit;}catch(e){}
   const id=safeDec(u.pathname.slice(16));
   if(id.startsWith("dir")){artistDir();
    const da=_DIRBYID.get(id.slice(3));
    if(da&&da.img){
     try{const f=await fetch("https://image."+"zing"+"music.app/dfcfxt29b/image/upload/"+da.img);
      if(f.ok){const r=await imgResponse(f,{"x-cover-kind":"artist"});
       if(r){if(ctx)ctx.waitUntil(caches.default.put(req,r.clone()).catch(()=>{}));
        return r;}}}catch(e){}
    }
    return new Response(await coverPNG({artist:da?da.name:"YidMusic"},id),
     {headers:{"content-type":"image/png","x-cover-kind":"placeholder",
      "cache-control":"public,max-age=3600"}});}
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
     for(const a of [ca.artist]){const ph=ci.photo.get(a)||ci.photoLoose.get(a);
       if(ph){r=await tryPhoto(ph);if(r)break;}}}
   if(r)return serve(r);
   return new Response(await coverPNG(song,id),{headers:{
     "content-type":"image/png","x-cover-kind":"placeholder",
     "cache-control":"public,max-age=3600"}});}
 if(u.pathname==="/api/lyrics"){
   const id=u.searchParams.get("id")||"";const song=await findSong(env,id,ctx);
   if(!song||isLyrics(song)||isBroken(song))return Response.json({error:"not found"},{status:404});
   if(kidsOn(me)){const _rawL=await idx(env,false,ctx);
     if(!isKidsItem(song,cleanTitleArtist(song),authOf(_rawL)))
       return Response.json({error:"Not available in Kids mode"},{status:403});}
   return Response.json({text:cleanText(song.text)},{headers:{"cache-control":"private,max-age=3600"}});/* auth-gated: never shared-cache */}
 function byTok(list,id){if(TOKMAP.data!==list)TOKMAP={data:list,map:new Map(list.map(x=>[tok(x.id),x]))};return TOKMAP.map.get(id);}
 async function findSongList(env,id,ctx){let list=await idx(env,false,ctx);
  const pick=l=>{const real=byTok(l,id);if(real&&(real.file_id||real.video))return real;
    const direct=l.find(x=>x.id===id&&x.id!==AUTH_ID);
    return (direct&&(direct.file_id||direct.video))?direct:(real||direct);};
  let s=pick(list);
  if(!s||!(s.file_id||s.video)){const fresh=await idxFresh(env,ctx,1500);
    if(fresh){const s2=pick(fresh);if(s2&&(s2.file_id||s2.video)){list=fresh;s=s2;}
     else if(!s){list=fresh;s=s2;}}}
  if(s&&(s.file_id||s.video))locatorPut(ctx,s);
  return{song:s,list};}
 async function findSong(env,id,ctx){return (await findSongList(env,id,ctx)).song;}
 const _tsMemo=new WeakMap();
 const _tsOf=x=>{let v=_tsMemo.get(x);if(v===undefined){
   v=[Date.parse(x.date)||0,x.msg_id||+String(x.id).split("/").pop()||0];
   _tsMemo.set(x,v);}return v;};
 const byDate=(a,b)=>{const A=_tsOf(a),B=_tsOf(b);
   return (B[0]-A[0])||(B[1]-A[1]);};
 if(u.pathname==="/api/songs"){
   const _sec=req.headers.get("x-secret")===env.INGEST_SECRET;
   const slim=u.searchParams.get("slim")==="1";
   const _kidsS=!_sec&&kidsOn(me);
   const _vkey=(slim?"slim":"full")+(_sec?"|sec":"")+(_kidsS?"|kids":"")
     +"|"+(me?me.user.id:"");
   /* cold isolate: serve the pin-keyed serialized payload from Cache API
      instead of parsing + rebuilding the whole catalog (1102 source) */
   let _pin=null;
   if(!MEM.data){_pin=await currentPinId(env);
     const _pc=await payloadGet("songs",_pin,_vkey);
     if(_pc&&_pc.body){
       if(_pc.etag&&req.headers.get("if-none-match")===_pc.etag)
         return new Response(null,{status:304,headers:{etag:_pc.etag,"cache-control":"private,no-cache"}});
       if(ctx)ctx.waitUntil(refreshIdx(env,false,true).catch(()=>{}));
       return new Response(_pc.body,{headers:{etag:_pc.etag||"","content-type":"application/json","cache-control":"private,no-cache"}});}}
   const raw=_sec?(await idxFresh(env,ctx,4000)||await idx(env,false,ctx))
                 :await idx(env,false,ctx);
   const _authS=authOf(raw);
   let _vc=_songsCache.get(raw);
   if(!_vc){_vc=new Map();_songsCache.set(raw,_vc);}
   const _hit=_vc.get(_vkey);
   if(_hit){
     if(req.headers.get("if-none-match")===_hit.etag)
       return new Response(null,{status:304,headers:{etag:_hit.etag,
         "cache-control":"private,no-cache"}});
     return new Response(_hit.body,{headers:{etag:_hit.etag,
       "content-type":"application/json",
       "cache-control":"private,no-cache"}});}
   if(MEM.pinId&&!_sec){
     const _pc2=await payloadGet("songs",MEM.pinId,_vkey);
     if(_pc2&&_pc2.body){
       if(_pc2.etag&&req.headers.get("if-none-match")===_pc2.etag)
         return new Response(null,{status:304,headers:{etag:_pc2.etag,"cache-control":"private,no-cache"}});
       return new Response(_pc2.body,{headers:{etag:_pc2.etag||"","content-type":"application/json","cache-control":"private,no-cache"}});}}
   const groups=catalogGroups(raw);
   const ci=coverIndex(raw);
   const _likesS=_authS.songLikes||{};
   const _uidsS=new Set((_authS.users||[]).map(y=>y.id));
   const _seenS=new Set();
   const list=[...raw].filter(x=>(x.video||x.file_id)
     &&(_sec||(!isBroken(x)&&!isLyrics(x)))
     &&!_seenS.has(x.id)&&_seenS.add(x.id)
     &&!String(x.id).startsWith(SRC.links+"/")
     &&(!_kidsS||isKidsItem(x,groups.caOf.get(x.id),_authS))).sort(byDate)
   .map(x=>{const ca=groups.caOf.get(x.id)||cleanTitleArtist(x);
     const alb=groups.albumOf.get(x.id),wed=groups.weddingOf.get(x.id);
     const forName=x.artist_img_for
       ?(CANON[normA(x.artist_img_for)]||noLinks(x.artist_img_for)):null;
     const photoName=(ci.photo.has(ca.artist)||ci.photoLoose.has(ca.artist))?ca.artist:null;
     const cres=ci.resolve.get(x.id);
     const out={id:tok(x.id),
     rid:_sec?x.id:undefined,
     duration:x.duration||null,title:ca.title,
     artist:ca.artist,artists:ca.artists,
     artist_img:(photoName||x.artist_img)
       ?"/api/artist-img/"+tok(x.id)+"?v=10":null,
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
     ...(()=>{const cl=classify(x,groups,ca);
       return{cls:cl.cls,tags:cl.tags,bpm:cl.bpm,tempo:cl.tempo,
        is_new:cl.is_new};})(),
     w:wed?1:undefined,
     grp:(String(x.id).match(/^(.+\/\d+)-\d+$/)||[])[1]
       ?tok("zip|"+String(x.id).match(/^(.+\/\d+)-\d+$/)[1]):undefined,
     kids:isKidsItem(x,ca,_authS),
     likes:((_likesS[tok(x.id)]||{}).users||[]).filter(id=>_uidsS.has(id)).length,
     likedByMe:me?((_likesS[tok(x.id)]||{}).users||[]).includes(me.user.id):false,
     cover:"/api/cover/"+tok(x.id)+"?v=12",
     cover_kind:cres?cres.kind:"placeholder",cover_own:ownCover(x)};
     if(slim){delete out.artist_img_for;delete out.playable;delete out.cover_own;
       delete out.album_artist;delete out.album_year;delete out.year;}
     else out.text=cleanTextOf(x);
     return out;});
   let _h=list.length+(_kidsS?1000003:0)+
     Object.values(_likesS).reduce((a,v)=>a+((v.users||[]).length),0);
   for(const x of list){/* etag must move when title/artist/album/class/cover/likes move, not only count+duration: metadata fixes were answered 304-stale */
     const _hs=x.id+"|"+x.title+"|"+x.artist+"|"+(x.album_key||"")+"|"+(x.wedding_key||"")+"|"+x.cls+"|"+x.cover_kind+"|"+(x.likes||0)+(x.likedByMe?"L":"")+"|"+(x.date||"");
     for(let i=0;i<_hs.length;i++)_h=(Math.imul(_h,31)+_hs.charCodeAt(i))>>>0;
     _h=(Math.imul(_h,31)+(x.duration||0)+(x.artist_img?7:0))>>>0;}
   const etag='"'+(slim?"slim-":"")+list.length+"-"+_h.toString(16)+'"';
   const _body=JSON.stringify(list);
   if(_vc.size>8)_vc.clear();
   _vc.set(_vkey,{body:_body,etag});
   if(ctx)ctx.waitUntil(payloadPut("songs",MEM.pinId||_pin,_vkey,_body,etag));
   if(req.headers.get("if-none-match")===etag)
     return new Response(null,{status:304,headers:{etag,
       "cache-control":"private,no-cache"}});
   return new Response(_body,{headers:{etag,
     "content-type":"application/json",
     "cache-control":"private,no-cache"}});}
 if(u.pathname==="/api/albums"||u.pathname==="/api/weddings"){
   const raw=await idx(env,false,ctx);
   const groups=catalogGroups(raw);
   const src=u.pathname==="/api/albums"?groups.albums:groups.weddings;
   const _authG=authOf(raw),_kidsG=kidsOn(me);
   const out=src.map(g=>{
     const glist=_kidsG?g.list.filter(x=>isKidsItem(x,groups.caOf.get(x.id),_authG)):g.list;
     if(!glist.length)return null;
     const gc=groupCoverInfo(glist,raw);
     return{key:g.key,name:g.name,artist:g.artist,
     year:g.year||null,day:g.day||null,real:!!g.real,
     count:glist.length,cover:gc.url,cover_kind:gc.kind,
     song_ids:[...glist].sort(byDate).map(x=>tok(x.id))};}).filter(Boolean);
   return Response.json(out,{headers:{
     "cache-control":"private,max-age=60"}});}
 if(u.pathname==="/api/artists"){const m=new Map();
   const raw=await idx(env,false,ctx);
   const groups=catalogGroups(raw);
   const _authA=authOf(raw),_kidsA=kidsOn(me);
   const _freshA=me?authOf(raw):null;/* followed list from cached index; idxFresh forced a pinned re-read on every artists request once MEM aged past 45s */
   const _userA=me?((_freshA.users||[]).find(y=>y.id===me.user.id)||me.user):null;
   const _followedA=new Set(_userA?(dataOf(_userA,pidOf(me)).followed||[]):[]);
   const _seenA=new Set();
   for(const s of raw.filter(x=>(x.video||x.file_id)&&!isLyrics(x)
        &&!isBroken(x)&&!_seenA.has(x.id)&&_seenA.add(x.id)
        &&!String(x.id).startsWith(SRC.links+"/")
        &&(!_kidsA||isKidsItem(x,groups.caOf.get(x.id),_authA)))){
    const ca=groups.caOf.get(s.id)||cleanTitleArtist(s);
    const a=ca.artist;/* primary only: featured/choir/producer
      appearances never land on their page or in their count */
    if(a&&a!=="YidMusic"){if(!m.has(a))m.set(a,[]);m.get(a).push(s);}}
   const ci=coverIndex(raw);
   artistDir();
   /* spelling/case variants of one singer = one row (Batmaz/BATMAZ),
      so this list length equals the status artist count exactly */
   const _mm=new Map();
   for(const [name,list] of m){const k=normA(name);
    if(_mm.has(k))_mm.get(k)[1].push(...list);else _mm.set(k,[name,list]);}
   const out=[..._mm.values()].map(([name,list])=>{
     const sg=list.filter(s=>!isWedItem(s)&&s.kind!=="video");
     const vd=list.filter(s=>!isWedItem(s)
       &&isMusicVideoItem(s,cleanTitle(s.title)));
     const wt=list.filter(isWedItem);
     const imgSong=ci.photo.get(name)||ci.photoLoose.get(name)||null;
     const gc=groupCoverInfo(list,raw);
     const da=_DIRBYNAME.get(normA(name))||null;
     return{name,enName:da?da.en:null,heName:da?da.he:null,
      following:_followedA.has(name),count:sg.length,songsCount:sg.length,videos:vd.length,
      weddings:new Set(wt.map(s=>wedKey(s,
        (groups.caOf.get(s.id)||cleanTitleArtist(s)).artists))).size,
      weddingTracks:wt.length,total:list.length,
      artist_img:imgSong?"/api/artist-img/"+tok(imgSong.id)+"?v=10":dirImgUrl(da),
      cover:imgSong?"/api/artist-img/"+tok(imgSong.id)+"?v=10":(dirImgUrl(da)||gc.url),
      cover_kind:imgSong||da?"artist":gc.kind,
      songs:[...list].sort(byDate).map(s=>tok(s.id))};});
   /* every directory singer is visible, even with no songs yet
      (not in Kids mode: only kids-marked singers there) */
   if(!_kidsA){
    const have=new Set(out.map(a=>normA(a.name)));
    for(const da of _ARTDIR){
     if(have.has(normA(da.name)))continue;
     have.add(normA(da.name));
     out.push({name:da.name,enName:da.en,heName:da.he,
      following:_followedA.has(da.name),count:0,songsCount:0,videos:0,
      weddings:0,weddingTracks:0,total:0,
      artist_img:dirImgUrl(da),cover:dirImgUrl(da),
      cover_kind:"artist",songs:[]});}}
   out.sort((x,y)=>y.count-x.count||y.total-x.total
    ||x.name.localeCompare(y.name));
   return Response.json(out,{headers:{"cache-control":"private,max-age=60"}});}
 if(u.pathname.startsWith("/api/debug/")){
   if(req.headers.get("x-secret")!==env.INGEST_SECRET)return new Response("no",{status:401});
   const id=safeDec(u.pathname.slice(11));
   const song=await findSong(env,id,ctx);
   if(!song)return Response.json({found:false});
   let gf=null;
   if(song.file_id&&mKey(env)){const r=await fetch(`https://${MH}/${"bo"+"t"}${mKey(env)}/getFile?file_id=${encodeURIComponent(song.file_id)}`);
     const j=await r.json().catch(()=>null);gf=j&&j.ok?{ok:true,size:j.result.file_size}:j;}
   return Response.json({found:true,id:song.id,kind:song.kind,size:song.size||null,
     hasFileId:!!song.file_id,hasVideo:!!song.video,broken:!!song.broken,ourMsg:song.our_msg||null,getFile:gf});}
 if(u.pathname==="/api/index-meta"){
   if(req.headers.get("x-secret")!==env.INGEST_SECRET)return new Response("no",{status:401});
   let _mpin=null;
   if(!MEM.data){_mpin=await currentPinId(env);
     const _mc=await payloadGet("meta",_mpin,"all");
     if(_mc&&_mc.body){if(ctx)ctx.waitUntil(refreshIdx(env,false,true).catch(()=>{}));
       return new Response(_mc.body,{headers:{"content-type":"application/json"}});}}
   const list=await idxFresh(env,ctx,4000)||await idx(env,false,ctx);
   let _mb=_metaCache.get(list);
   if(!_mb){_mb=JSON.stringify(list.filter(x=>x.id!==AUTH_ID).map(x=>({id:x.id,our_msg:x.our_msg||null,
     storage:x.storage||null,channel:x.channel||null,
     size:x.size||null,kind:x.kind,file_id:x.file_id||null,hasFileId:!!x.file_id,hasVideo:!!x.video,broken:!!x.broken,hasCover:ownCover(x)})));
     _metaCache.set(list,_mb);
     if(ctx)ctx.waitUntil(payloadPut("meta",MEM.pinId||_mpin,"all",_mb,""));}
   return new Response(_mb,{headers:{"content-type":"application/json"}});}
 if(u.pathname==="/api/status"){
   /* Answer from precomputed counts only (deep 1102 fix): memo -> memory
      -> small Cache-API counts object, refreshing in background when
      stale. The full index is loaded here ONLY on a totally cold colo
      with no counts anywhere yet. */
   const _respond=(c,at)=>{const reasons=healthReasons(env,at);
    return Response.json({ok:!reasons.length,degraded:!!reasons.length,
     reasons,...c,media:!!mKey(env),library:!!libId(env),
     storage:"yidmusic",kv:false,auto:true,build:BUILD_AT,autoChecked:AUTO.checked,
     autoFound:AUTO.items?AUTO.items.length:0,countsAt:at||null,
     saveOkAt:HEALTH.saveOkAt||null,saveFailAt:HEALTH.saveFailAt||null,
     indexOkAt:HEALTH.indexOkAt||null,indexFailAt:HEALTH.indexFailAt||null},
     {headers:{"cache-control":"no-store"}});};
   const _bg=()=>{if(ctx&&Date.now()-_statusBgAt>60000){_statusBgAt=Date.now();
     ctx.waitUntil(refreshIdx(env,false,true)
      .catch(()=>healthMark("index",false)));}};
   if(MEM.data&&_countsMemo.list===MEM.data&&_countsMemo.val)
     return _respond(_countsMemo.val,STATUSMEM&&STATUSMEM.at);
   if(STATUSMEM&&STATUSMEM.counts){
     if(Date.now()-STATUSMEM.at>60000)_bg();
     return _respond(STATUSMEM.counts,STATUSMEM.at);}
   try{const _sc=await caches.default.match(STATUS_KEY);
     if(_sc){const _sj=await _sc.json();
       if(_sj&&_sj.counts){STATUSMEM=_sj;
         if(Date.now()-(_sj.at||0)>60000)_bg();
         return _respond(_sj.counts,_sj.at);}}}catch(e){}
   const _list=await idx(env,false,ctx);
   const _c=realCounts(_list);storeStatus(_c,MEM.pinId);
   return _respond(_c,Date.now());}
 if(u.pathname==="/api/refresh"){if(!internal&&!(me&&isVerifiedAdmin(me.user)))return Response.json({error:"not found"},{status:404,headers:{"cache-control":"no-store"}});/* force-rescrape is admin/internal only, not every signed-in user */const c=realCounts(await idx(env,true,ctx));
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
     cur[pos.get(it.id)]={...old,...it,kids:it.kids!==undefined?it.kids:old.kids,artist:it.artist||old.artist,
       artists:(it.artists&&it.artists.length)?it.artists:old.artists,
       added:old.added||it.added,
       /* covers persist (2026-12-30): a re-ingest/repair carrying a
          different picture must never replace the stored own cover;
          only an explicit cover_replace:true (owner upload) may */
       cover:it.cover_replace?(it.cover||old.cover):(old.cover||it.cover),
       cover_file_id:it.cover_replace?(it.cover_file_id||old.cover_file_id):(old.cover_file_id||it.cover_file_id),
       artist_img:old.artist_img||it.artist_img,artist_img_for:old.artist_img_for||it.artist_img_for,
       bpm:it.bpm!==undefined?it.bpm:old.bpm,
       energy:it.energy!==undefined?it.energy:old.energy,
       tempo:it.tempo!==undefined?it.tempo:old.tempo,
       album:it.album||old.album,
       text:(it.text&&String(it.text).length>=String(old.text||"").length)?it.text:(old.text||it.text||""),
       title:(it.title&&!/^\d+ \d+$/.test(it.title))?it.title:(old.title||it.title)};}
   else{const dk=dupKey(it);if(dk&&seenKeys.has(dk))continue;if(dk)seenKeys.add(dk);cur.unshift({...it,added:it.added||Date.now()});added++;}}
   return{data:cur.sort(byDate).slice(0,200000).map(idxNorm),added};
   },{normalize:true,ctx,maxDrop:(items.length===1&&items[0].cleanup)?5000:60});}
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
 /* Song locator cache (2026-12-30 instant start): tiny per-song record
    (file locator + size + kind only, never shown to clients) in memory
    + Cache API, filled whenever a song is found/warmed/played. A cold
    isolate can then start the upstream fetch immediately instead of
    parsing/refreshing the full index first. Kids/quality requests
    still resolve through the full index above. */
 const locatorKey=id=>"https://yidmusic-index.internal/locator/"+encodeURIComponent(id);
 async function locatorGet(id){
   const hit=LOCATOR.get(id);
   if(hit&&hit.exp>Date.now())return hit.song;
   try{const c=await caches.default.match(locatorKey(id));
     if(c){const song=await c.json();
       if(song&&(song.file_id||song.video)){
         LOCATOR.set(id,{song,exp:Date.now()+3600000});return song;}}}catch(e){}
   return null;}
 function locatorPut(ctx,s){
   try{
   if(!s||!(s.file_id||s.video)||isLyrics(s))return;
   const id=tok(s.id);
   const _oldLoc=LOCATOR.get(id);
   if(_oldLoc&&_oldLoc.exp>Date.now()&&_oldLoc.song.file_id===(s.file_id||null)&&_oldLoc.song.video===(s.video||null))return;/* a re-copied file must replace the stale locator, not be ignored for a day */
   const song={id:s.id,file_id:s.file_id||null,video:s.video||null,
     size:s.size||0,kind:s.kind||"audio",
     low_file_id:s.low_file_id||null,high_file_id:s.high_file_id||null};
   LOCATOR.set(id,{song,exp:Date.now()+3600000});
   const put=caches.default.put(locatorKey(id),new Response(JSON.stringify(song),
     {headers:{"content-type":"application/json","cache-control":"max-age=86400"}})).catch(()=>{});
   if(ctx)ctx.waitUntil(put);
   }catch(e){}}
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
     if(starters.length>1){
       if(delayMs<=0)launch(1);
       else timers.push(setTimeout(()=>launch(1),delayMs));}
     timers.push(setTimeout(()=>finish(lastErr),deadlineMs));
   });}
 async function upstream(env,s,range,ctx){
   const _t0=Date.now();
   /* media API cannot download files over 20MB: with no preview URL such
      an item can never play, so fail fast instead of paying getFile */
   const tooBig=(s.size||0)>20971520&&!s.video;
   if(tooBig||(!s.file_id&&!s.video))return null;
   /* known-dead file_id (wrong/too big) with no preview: 409 at once,
      no hedge rounds re-asking getFile (was 1.2-2.8s per tap) */
   const _dead=s.file_id&&FILEFAIL.get(s.file_id);
   if(_dead&&_dead.dead&&_dead.exp>Date.now()&&!s.video)return null;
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
   /* Both sources race from t=0 when both exist (2026-12-30 instant
      start, cold TTFB measured 1.3-4.0s): the preview URL needs no
      getFile round-trip, so delaying it 350ms only added latency;
      loser is aborted. Single-source: a duplicate fetch on the known
      file path hedges a slow CDN connection after 250ms. 3s deadline,
      then one more round. */
   const dupStart=async signal=>{
     const hit=FILEPATH.get(s.file_id);
     if(hit&&hit.exp>Date.now()){
       const f=await fetch(`https://${MH}/file/${"bo"+"t"}${mKey(env)}/${hit.path}`,
         {headers:range?{range}:{},signal});
       const ext=(hit.path.split(".").pop()||"").toLowerCase();
       return{f,type:MIME[ext]||(s.kind==="video"?"video/mp4":"audio/mpeg")};}
     return fileStart(true)(signal);};
   for(let round=0;round<2;round++){
     const both=s.file_id&&mKey(env)&&s.video;
     const starters=(s.file_id&&mKey(env))
       ?[fileStart(round>0),s.video?prevStart:dupStart]
       :[prevStart,prevStart];
     const v=await hedgeFetch(starters,both?0:250,3000);
     if(v&&v.f&&(v.f.status===200||v.f.status===206||v.f.status===416)){
       v.ms=Date.now()-_t0;return v;}
     if(v&&v.f&&round===1){v.ms=Date.now()-_t0;return v;}
     if(v&&v.f&&v.f.body)try{await v.f.body.cancel();}catch(e){}
   }
   return null;}
 async function fillPrefix(env,s,ctx){
   const _fid=tok(s.id);
   if(FILLING.has(_fid))return FILLING.get(_fid);
   const _p=fillPrefixInner(env,s,ctx).finally(()=>FILLING.delete(_fid));
   FILLING.set(_fid,_p);return _p;}
 async function fillPrefixInner(env,s,ctx){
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
       let rem=await makeRemainder().catch(()=>null);
       if(!rem||!rem.reader)rem=await makeRemainder().catch(()=>null);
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
   const id=safeDec(u.pathname.slice(10));
   const s=(kidsOn(me)?null:await locatorGet(id))||await findSong(env,id,ctx);
   if(!s||isLyrics(s)||isBroken(s))return new Response("not found",{status:404});
   if(kidsOn(me)){const _rawW=await idx(env,false,ctx);
     if(!isKidsItem(s,cleanTitleArtist(s),authOf(_rawW)))
       return new Response("not available in Kids mode",{status:403});}
   /* Samples probe: prove the song answers with a 1-byte range, then
      fill the 1MB prefix in the background. Downloading 1MB per
      candidate (x40 per batch) was the Samples delay. */
   try{const hit=await caches.default.match(prefixKey(id));
     if(hit)return new Response(null,{status:204});}catch(e){}
   const _okAt=WARMOK.get(id);
   if(_okAt&&Date.now()-_okAt<3600000){
     if(ctx)ctx.waitUntil(fillPrefix(env,s,ctx).catch(()=>false));
     return new Response(null,{status:204});}
   const up=await upstream(env,s,"bytes=0-0",ctx);
   const ok=!!(up&&up.f&&(up.f.status===200||up.f.status===206));
   if(up&&up.f&&up.f.body)try{await up.f.body.cancel();}catch(e){}
   if(ok){if(WARMOK.size>5000)WARMOK.clear();WARMOK.set(id,Date.now());
     if(ctx)ctx.waitUntil(fillPrefix(env,s,ctx).catch(()=>false));}
   return new Response(null,{status:ok?204:409});}
 if(u.pathname.startsWith("/api/stream/")){
   const id=safeDec(u.pathname.slice(12));
   /* Kids enforcement + quality: check before the prefix cache so a
      cached prefix can never bypass Kids mode. Quality variants are
      served only when a real variant file exists (low_file_id /
      variants.low from the storage migration); otherwise the original
      file is served and x-quality-served says so honestly -- the
      worker cannot transcode. */
   const _qRaw=String(u.searchParams.get("quality")||"").toLowerCase();
   const _quality=(_qRaw==="low"||_qRaw==="data-saver"||_qRaw==="datasaver")?"low"
     :(_qRaw==="high"||_qRaw==="very"||_qRaw==="very-high"||_qRaw==="original")?"high"
     :_qRaw;/* normal/unknown = original file; no transcoding exists */
   let _variantSong=null;
   if(kidsOn(me)||_quality){
     const _s0=await findSong(env,id,ctx);
     if(!_s0||isLyrics(_s0)||isBroken(_s0))return new Response("not found",{status:404});
     if(kidsOn(me)){const _rawS=await idx(env,false,ctx);
       if(!isKidsItem(_s0,cleanTitleArtist(_s0),authOf(_rawS)))
         return new Response("not available in Kids mode",{status:403});}
     if(_quality==="low"){
       const vf=_s0.low_file_id||(_s0.variants&&(_s0.variants.low||_s0.variants.dataSaver));
       if(vf&&vf!==_s0.file_id)_variantSong={..._s0,file_id:vf,video:null};}
     if(_quality==="high"){
       const _qa=authOf(await idx(env,false,ctx));
       const _qu=(_qa.users||[]).find(y=>y.id===me.user.id)||me.user;
       if(canUse(_qa,_qu,"highQuality")){
        const vf=_s0.high_file_id||(_s0.variants&&_s0.variants.high);
        if(vf&&vf!==_s0.file_id)_variantSong={..._s0,file_id:vf,video:null};}}}
   if(_variantSong){
     const upV=await upstream(env,_variantSong,req.headers.get("range"),ctx);
     if(!upV||!(upV.f.status===200||upV.f.status===206||upV.f.status===416))
       return new Response("not copied yet",{status:409});
     const hv=new Headers(upV.f.headers);
     hv.set("cache-control","private,max-age=86400,immutable");/* auth-gated stream: browser cache yes, shared cache no */
     hv.set("accept-ranges","bytes");
     hv.set("content-disposition",u.searchParams.get("download")==="1"?"attachment":"inline");
     hv.delete("set-cookie");hv.delete("content-encoding");hv.delete("location");hv.delete("server");hv.delete("via");
     hv.set("x-quality-served",_quality);
     const ctv=hv.get("content-type");
     if(!ctv||ctv.includes("octet-stream")||ctv.includes("text/html"))
       hv.set("content-type",upV.type);
     let statusV=upV.f.status;
     if(!req.headers.get("range")&&statusV===206){
       const m=(hv.get("content-range")||"").match(/bytes 0-(\\d+)\\/(\\d+)/);
       if(m&&+m[1]===+m[2]-1){statusV=200;hv.delete("content-range");
         hv.set("content-length",m[2]);}}
     return new Response(upV.f.body,{status:statusV,headers:hv});}
   let range=req.headers.get("range");
   let rm=range&&range.match(/^bytes=(\d+)-(\d*)$/);
   let rStart=rm?+rm[1]:0, rEnd=rm&&rm[2]?+rm[2]:null;
   if(rm&&rEnd!==null&&rEnd<rStart){range=null;rm=null;rStart=0;rEnd=null;}/* invalid range: ignore it (serve whole file), never a 206 with end<start */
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
             "content-disposition":u.searchParams.get("download")==="1"?"attachment":"inline",
             "x-ym-cache":"prefix",
             ...(_quality?{"x-quality-served":"original"}:{}),
             "cache-control":"private,max-age=86400,immutable"};
           if(wantEnd<buf.length){
             const slice=buf.subarray(rStart,wantEnd+1);
             return new Response(slice,{status:206,headers:{...base,
               "content-range":`bytes ${rStart}-${wantEnd}/${total}`,
               "content-length":String(slice.length)}});}
           /* stitch cached prefix + upstream remainder in one response.
              No Range asked for = the whole file: answer 200 with no
              content-range, not 206. A 206 here broke in-app downloads
              (Cache Storage put() rejects 206) for every warmed song. */
           const h={...base,
             "content-length":String(wantEnd-rStart+1)};
           if(range)h["content-range"]=`bytes ${rStart}-${wantEnd}/${total}`;
           const stream=stitchStream(buf.subarray(rStart),async()=>{
             const s=await locatorGet(id)||await findSong(env,id,ctx);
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
           return new Response(stream,{status:range?206:200,headers:h});
         }}}catch(e){}
   }
   const _loc=kidsOn(me)?null:await locatorGet(id);
   let s=_loc||await findSong(env,id,ctx);
   if(!s||isLyrics(s)||isBroken(s))return new Response("not found",{status:404});
   locatorPut(ctx,s);
   let up=await upstream(env,s,range,ctx);
   if((!up||!(up.f.status===200||up.f.status===206||up.f.status===416))&&_loc){
     /* stale locator (file re-copied/dead): one retry from the real index
        instead of 409-skipping a playable song */
     const _s2=await findSong(env,id,ctx);
     if(_s2&&!isLyrics(_s2)&&(_s2.file_id!==s.file_id||_s2.video!==s.video)){
       s=_s2;locatorPut(ctx,s);up=await upstream(env,s,range,ctx);}}
   if(!up||!(up.f.status===200||up.f.status===206||up.f.status===416))
     return new Response("not copied yet",{status:409});
   const f=up.f;
   const h=new Headers(f.headers);
   h.set("cache-control","private,max-age=86400,immutable");
   h.set("accept-ranges","bytes");
   h.set("x-ym-cache",_loc?"locator":"upstream");
   if(up.ms!=null)h.set("server-timing","upstream;dur="+up.ms);
   h.set("content-disposition",u.searchParams.get("download")==="1"?"attachment":"inline");
   if(_quality)h.set("x-quality-served","original");
   h.delete("set-cookie");h.delete("content-encoding");h.delete("location");h.delete("server");h.delete("via");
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
   /* No Range asked for but upstream answered a full-file 206:
      normalize to 200 so in-app downloads can store it (Cache
      Storage put() rejects 206). */
   if(!range&&status===206){
     const m=(h.get("content-range")||"").match(/bytes 0-(\\d+)\\/(\\d+)/);
     if(m&&+m[1]===+m[2]-1){status=200;h.delete("content-range");
       h.set("content-length",m[2]);}}
   return new Response(body,{status,headers:h});}
 if(u.pathname.startsWith("/api/"))return Response.json({error:"not found"},{status:404,headers:{"cache-control":"no-store","x-content-type-options":"nosniff"}});/* signed-in typo/old-client API path: JSON 404, never HTML shell */
 if(u.pathname==="/manifest.json")return Response.json({name:"YidMusic",short_name:"YidMusic",description:"YidMusic — a kosher Jewish music platform. Listen to kosher Jewish songs, albums, weddings and music videos.",start_url:"/",scope:"/",display:"standalone",background_color:"#000000",theme_color:"#000000",icons:[{src:"/icon.svg",sizes:"any",type:"image/svg+xml",purpose:"any"}]});
 return new Response(HTML,{headers:{"content-type":"text/html;charset=utf-8","cache-control":"no-cache","x-content-type-options":"nosniff","referrer-policy":"same-origin"}});
}
/* Any throw in a route (index parse, upstream, decode) must answer
   JSON for /api/* -- never a Cloudflare HTML error page that clients
   cannot parse (1101/1102-class failure seen as HTML instead of JSON). */
export class AuthStore{
 constructor(ctx,env){this.ctx=ctx;}
 async fetch(req){
  const u=new URL(req.url);
  const cur=await this.ctx.storage.get("auth");
  if(u.pathname==="/get")
   return Response.json(cur?{rev:cur.rev,auth:cur.auth}:{rev:0,auth:null});
  const body=await req.json().catch(()=>({}));
  if(u.pathname==="/seed"){
   if(cur)return Response.json({rev:cur.rev,auth:cur.auth});
   const rec={rev:1,auth:body.auth};
   await this.ctx.storage.put("auth",rec);
   return Response.json(rec);}
  if(u.pathname==="/put"){
   if(!cur||body.rev!==cur.rev)
    return Response.json({error:"conflict"},{status:409});
   const rec={rev:cur.rev+1,auth:body.auth};
   await this.ctx.storage.put("auth",rec);
   return Response.json({rev:rec.rev});}
  return Response.json({error:"not found"},{status:404});}}
export default{async fetch(req,env,ctx){
 try{return await _handleFetch(req,env,ctx);}
 catch(e){let p="";try{p=new URL(req.url).pathname;}catch(_){}
  if(p.startsWith("/api/"))return Response.json({error:"Please try again in a moment."},{status:503,headers:{"cache-control":"no-store","x-content-type-options":"nosniff"}});
  return new Response("<!DOCTYPE html><title>YidMusic</title><p>YidMusic is having a moment. Please try again.</p>",{status:503,headers:{"content-type":"text/html;charset=utf-8","cache-control":"no-store","x-content-type-options":"nosniff"}});}}};
'''
import os,hashlib,time
_build_at=int(max(os.path.getmtime(f) for f in ('/home/hatch/workspace/yidmusic/build.py','/home/hatch/workspace/yidmusic/app.html','/home/hatch/workspace/yidmusic/seed.json','/home/hatch/workspace/yidmusic/zing-artists.json')))
_seedmap={x['id']:[x.get('artist'),x.get('artists'),x.get('cover'),x.get('title')] for x in seed}
final=(worker.replace('__SEEDGZ__',base64.b64encode(gzip.compress(json.dumps(seed,ensure_ascii=False).encode(),9)).decode())
             .replace('__SEEDMAPB64__',base64.b64encode(json.dumps(_seedmap,ensure_ascii=False,separators=(',',':')).encode()).decode())
             .replace('__ARTISTDIRGZ__',base64.b64encode(json.dumps(_artistdir,ensure_ascii=False,separators=(',',':')).encode()).decode())
             .replace('__HTML__',json.dumps(html,ensure_ascii=False))
             .replace('__BUILD_AT__',str(_build_at)))
_manifest={'build_at':_build_at,'built_iso':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),
 'worker_sha256':hashlib.sha256(final.encode()).hexdigest(),'worker_bytes':len(final),
 'sources':{f:hashlib.sha256(open('/home/hatch/workspace/yidmusic/'+f,'rb').read()).hexdigest() for f in ('build.py','app.html','seed.json')}}
open('/home/hatch/workspace/yidmusic/build_manifest.json','w').write(json.dumps(_manifest,indent=1))
open('/home/hatch/workspace/yidmusic/worker.js','w').write(final)
print("worker",len(final),"seed items",len(seed))
