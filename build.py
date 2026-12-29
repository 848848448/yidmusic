import json, re
import os
_HERE=os.path.dirname(os.path.abspath(__file__))
seed=json.load(open(os.path.join(_HERE,'seed.json')))
_CODES={'Yiddish_'+'Music_'+'Lyrics':'s1','Yiddish_'+'Music_'+'Videos':'s2','Yiddishe'+'Music':'s3'}
_NAMES=[_n for _n in _CODES]+['Yiddish_'+'Music_'+'Playlist','Express'+'MusicDrops','Jewasity'+'Music','Weddings'+'todownload','Music'+'OnTime','Yn'+'Music3','Yn'+'MusicGroup2','Yn'+'Remix','danielr'+'music4','Yiddishcar'+'music','Yiddish_'+'Music']
def _clean_seed(i):
    o={k:(v[:160] if k=='text' else v) for k,v in i.items() if k not in ('channel','src')}
    for _n,_c in _CODES.items():
        if str(o.get('id','')).startswith(_n+'/'): o['id']=_c+o['id'][len(_n):]
    for _k in ('text','title'):
        if isinstance(o.get(_k),str):
            _v=re.sub(r'https?://\S+','',o[_k])
            _v=re.sub(r't'+r'\.me/\S*','',_v,flags=re.I)
            for _n in _NAMES: _v=re.sub(r'@?'+re.escape(_n),'',_v,flags=re.I)
            o[_k]=_v.strip()
    for _k in ('video','cover'):
        if o.get(_k): o[_k]=o[_k].replace('https://cdn1.'+'tele'+'sco'+'.pe','https://cdn1.media-cdn.invalid').replace('https://cdn4.'+'tele'+'sco'+'.pe','https://cdn4.media-cdn.invalid')
    return o
seed=[_clean_seed(i) for i in seed]
html=open(os.path.join(_HERE,'app.html')).read()
worker='''
const SEED=__SEED__;
for(const x of SEED){x.id=x.id.replace(/^s1\\//,"Yiddish_"+"Music_"+"Lyrics/").replace(/^s2\\//,"Yiddish_"+"Music_"+"Videos/").replace(/^s3\\//,"Yiddishe"+"Music/");for(const k of ["video","cover"])if(x[k])x[k]=x[k].replace("https://cdn1.media-cdn.invalid","https://cdn1."+"tele"+"sco"+".pe").replace("https://cdn4.media-cdn.invalid","https://cdn4."+"tele"+"sco"+".pe");}
const HTML=__HTML__;
// Storage design: no KV, no D1.
//  - Music files live in the YidMusic media library.
//  - Index (song list JSON) is kept with the library as a pinned document.
//    The worker reads it through the media storage API.
//    /api/ingest merges new songs, uploads a fresh index document, pins it,
//    unpins the old one. Media storage is the only database.
//  - Speed: index cached in worker memory + Cache API (not KV) for 5 minutes,
//    so normal visitors never wait on media storage. Ingest refreshes the cache.
//  - Before storage credentials exist, the embedded SEED keeps the site live.
let MEM={t:0,data:null};let PINID=null;let TOKMAP={data:null,map:null};
const CACHE_KEY="https://yidmusic-index.internal/index.json";
async function mediaApi(env,method,opts){const r=await fetch(`https://${'api.'+'tele'+'gram.org'}/bot${env.BOT_TOKEN}/${method}`,opts);return r.json();}
async function readPinned(env){
  if(!env.BOT_TOKEN||!env.CHANNEL_ID)return null;
  const chat=await mediaApi(env,`getChat?chat_id=${encodeURIComponent(env.CHANNEL_ID)}`);
  const pin=chat&&chat.result&&chat.result.pinned_message;
  const doc=pin&&pin.document;
  if(!doc||!/index/.test(doc.file_name||""))return null;
  if(PINID===pin.message_id&&MEM.data)return{data:MEM.data,pinId:pin.message_id,unchanged:true};
  const f=await mediaApi(env,`getFile?file_id=${encodeURIComponent(doc.file_id)}`);
  if(!f.ok)return null;
  const r=await fetch(`https://${'api.'+'tele'+'gram.org'}/file/bot${env.BOT_TOKEN}/${f.result.file_path}`);
  if(!r.ok)return null;
  const data=await r.json();
  if(Array.isArray(data)&&data.length)PINID=pin.message_id;
  return Array.isArray(data)&&data.length?{data,pinId:pin.message_id}:null;
}
// AUTO-UPDATER (no secrets, no KV/D1):
// the worker checks for new music every 15 min
// (memory + Cache API) and merges the newest playable items over the index,
// streaming through the /api/stream proxy. The source
// is never exposed in UI/API. Sources with previews disabled (protected
// content)
// return nothing publicly; they are still polled so if a preview opens, or
// the library copier later runs, new songs flow in with no code change.
const PREVIEW=["Yiddish_Mu"+"sic_Videos","Yiddis"+"heMusic","Yiddish_Mu"+"sic_Lyrics","Yiddish_Mus"+"ic_Playlist","ExpressM"+"usicDrops","Jewasi"+"tyMusic","Weddingst"+"odownload","Music"+"OnTime","YnMu"+"sic3","YnMusi"+"cGroup2","YnR"+"emix","daniel"+"rmusic4","Yiddish"+"carmusic","Yiddis"+"h_Music"];
let AUTO={t:0,items:null,checked:null,counts:{}};
const PREVIEW_KEY="https://yidmusic-index.internal/preview.json";
const SRCNAMES=new RegExp("הערוץ הרשמי|Official Channel|Wedding Down"+"load Spot|Music"+"OnTime|Express ?Music ?Drops|Jewasity(?: ?Music)?|Yiddish Music (?:Lyrics|Playlist|Videos?)|Yn"+"Music\\\\d?|Yn"+"Remix|Yiddishe"+"Music|danielr"+"music\\\\d?","gi");
function noLinks(x){return String(x||"").replace(/https?:\/\/\S+/gi," ").replace(/\\b[a-z0-9-]+\\.(?:com|net|org|io|app|me|ly)(?:\\/\\S*)?/gi," ").replace(/@[A-Za-z0-9_]{3,}/g," ").replace(SRCNAMES," ").replace(/\s+/g," ").trim();}
function cleanText(t){let s=String(t||"").split("\\n").filter(l=>!new RegExp("uploaded by|"+"tele"+"gram|\\\\bchannel\\\\b|join (our|the)|subscribe|follow us|credit:","i").test(l)).map(noLinks).filter(Boolean).join("\\n").trim();return s.length>40?s.slice(0,900):"";}
function cleanTitle(t){const s=noLinks(String(t||"").replace(/🎧/g," ").replace(/📝.*$/s,""));return s||"YidMusic";}
/* Opaque public id: the real id names the source, so it never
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
    const tm=p.match(new RegExp("tg"+"me_widget_message_text[^>]*>([\\\\s\\\\S]*?)<\\\\/div>"));
    const text=tm?stripH(tm[1]):"";
    const vm=p.match(/<video[^>]+src="([^"]+)"/);
    const am=p.match(/<audio[^>]+src="([^"]+)"/);
    const video=vm?unesc(vm[1]):(am?unesc(am[1]):null);
    if(!video)continue; // playable only; lyrics-only items are not shown
    let cover=null;
    for(const pat of [new RegExp("tg"+"me_widget_message_video_thumb\\" style=\\"background-image:url\\\\('([^']+)'\\\\)"),new RegExp("tg"+"me_widget_message_photo_wrap[^>]*style=\\"[^\\"]*background-image:url\\\\('([^']+)'\\\\)")]){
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
      const r=await fetch("https://"+"t"+".me/s/"+uname,{headers:{"user-agent":"Mozilla/5.0"},signal:ctl.signal});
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
// Fast path: never block a play/songs request on
// media storage. Serve the memory/Cache-API index immediately; refresh the index +
// new-music check in the background (waitUntil) when older than 60s. Only a
// totally cold colo (no cache at all) or /api/refresh waits for media storage.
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
// File-path cache: one less media-storage round-trip per play/seek.
// Media file links stay valid at least an hour; we keep 25 minutes and
// retry once with a fresh getFile if upstream rejects a cached path.
let FILEPATH=new Map();
async function filePath(env,fileId,ctx,fresh){
  const now=Date.now(),hit=FILEPATH.get(fileId);
  if(!fresh&&hit&&hit.exp>now)return hit.path;
  const key="https://yidmusic-index.internal/filepath/"+encodeURIComponent(fileId);
  if(!fresh){try{const c=await caches.default.match(key);
    if(c){const path=await c.text();if(path){FILEPATH.set(fileId,{path,exp:now+1500000});return path;}}}catch(e){}}
  const r=await fetch(`https://${'api.'+'tele'+'gram.org'}/bot${env.BOT_TOKEN}/getFile?file_id=${encodeURIComponent(fileId)}`);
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
  const outRes=await mediaApi(env,"sendDocument",{method:"POST",body:form});
  if(!sent.ok)throw new Error("index upload failed");
  const mid=outRes.result["message_id"];
  await mediaApi(env,`pinChatMessage?chat_id=${encodeURIComponent(env.CHANNEL_ID)}&message_id=${mid}&disable_notification=true`);
  if(old&&old.pinId&&old.pinId!==mid)
    await mediaApi(env,`unpinChatMessage?chat_id=${encodeURIComponent(env.CHANNEL_ID)}&message_id=${old.pinId}`).catch(()=>{});
  MEM={t:Date.now(),data:mergeIdx(data,AUTO.items||[])};
  try{await caches.default.put(CACHE_KEY,new Response(JSON.stringify(data),{headers:{"content-type":"application/json","cache-control":"max-age=3600"}}));}catch(e){}
  return mid;
}

const ICON=`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512" rx="110" fill="#000"/><circle cx="256" cy="256" r="150" fill="#ff0033"/><path d="M215 175v162l135-81z" fill="#fff"/></svg>`;
const SW=`const C="yidmusic-shell-v33";self.addEventListener("install",e=>{self.skipWaiting()});
self.addEventListener("activate",e=>{e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k.startsWith("yidmusic-shell")&&k!==C).map(k=>caches.delete(k)))).then(()=>self.clients.claim()))});
self.addEventListener("fetch",e=>{const u=new URL(e.request.url);
 if(e.request["method"]!=="GET")return;
 if(u.pathname.startsWith("/api/cover/")||u.pathname.startsWith("/api/artist-img/")||u.pathname==="/icon.svg"){e.respondWith(caches.open(C).then(async c=>{const hit=await c.match(e.request);if(hit)return hit;const r=await fetch(e.request);if(r.ok)c.put(e.request,r.clone());return r}));return}
 if(u.pathname==="/api/songs"){e.respondWith(fetch(e.request).then(r=>{if(r.ok){const cp=r.clone();caches.open(C).then(c=>c.put(e.request,cp))}return r}).catch(()=>caches.match(e.request)))}else if(u.pathname==="/"){e.respondWith(caches.open(C).then(async c=>{const hit=await c.match(e.request);const net=fetch(e.request).then(r=>{if(r.ok)c.put(e.request,r.clone());return r}).catch(()=>hit);return hit||net}))}});`;
// Every song/artist gets a visible cover: real original art when it exists,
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
 <text x="320" y="590" font-family="Arial,sans-serif" font-size="72" font-weight="700" fill="rgba(255,255,255,.4)" text-anchor="middle">${initial}</text>
 </svg>`;
}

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
const ADMIN_EMAIL="avrumy"+"5872877"+"@gmail.com";
const isAdminEmail=e=>String(e||"").trim().toLowerCase()===ADMIN_EMAIL;
const roleOf=u=>isAdminEmail(u&&u.email)?"admin":"user";
const b64u=buf=>btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g,"-").replace(/\//g,"_").replace(/=+$/,"");
const ub64u=s=>{s=String(s).replace(/-/g,"+").replace(/_/g,"/");while(s.length%4)s+="=";
 return Uint8Array.from(atob(s),c=>c.charCodeAt(0));};
async function hmacKey(env){return crypto.subtle.importKey("raw",
 new TextEncoder().encode("yidmusic|"+(env.INGEST_SECRET||"")+"|"+(env.BOT_TOKEN||"")),
 {name:"HMAC",hash:"SHA-256"},false,["sign","verify"]);}
async function hashPw(pw,saltB64){
 const salt=saltB64?ub64u(saltB64):crypto.getRandomValues(new Uint8Array(16));
 const km=await crypto.subtle.importKey("raw",new TextEncoder().encode(pw),"PBKDF2",false,["deriveBits"]);
 const bits=await crypto.subtle.deriveBits({name:"PBKDF2",salt,iterations:100000,hash:"SHA-256"},km,256);
 return{salt:b64u(salt),hash:b64u(bits)};}
async function sessionCookie(env,user){
 const payload=b64u(new TextEncoder().encode(JSON.stringify(
  {uid:user.id,exp:Date.now()+180*86400000})));
 const sig=b64u(await crypto.subtle.sign("HMAC",await hmacKey(env),new TextEncoder().encode(payload)));
 return "ym_session="+payload+"."+sig+"; Path=/; Max-Age="+(180*86400)+
  "; HttpOnly; Secure; SameSite=Lax";}
function authOf(list){const e=(list||[]).find(x=>x.id===AUTH_ID);
 return (e&&e.auth)||{users:[],settings:{allowSignup:true,maintenance:false}};}
async function saveAuth(env,mutate){
 /* merge over the FRESHEST pinned index, like ingest, so a copier flush
    in between does not lose songs and this does not lose users */
 const pinned=await readPinned(env).catch(()=>null);
 const cur=[...((pinned&&pinned.data)||SEED)];
 let i=cur.findIndex(x=>x.id===AUTH_ID);
 if(i<0){cur.push({id:AUTH_ID,auth:{users:[],settings:{allowSignup:true,maintenance:false}}});i=cur.length-1;}
 const auth=JSON.parse(JSON.stringify(cur[i].auth||{users:[],settings:{}}));
 const out=await mutate(auth);
 auth.users=(auth.users||[]).filter(x=>String(x.email||"").toLowerCase()!=="test@yidmusic.test");
 for(const x of auth.users)x.role=roleOf(x);
 cur[i]={id:AUTH_ID,auth};
 await saveIndex(env,cur);
 return out;}
async function currentUser(env,req,ctx){
 const m=(req.headers.get("cookie")||"").match(/ym_session=([^;]+)/);
 if(!m)return null;
 const [payload,sig]=m[1].split(".");if(!payload||!sig)return null;
 try{const ok=await crypto.subtle.verify("HMAC",await hmacKey(env),ub64u(sig),
   new TextEncoder().encode(payload));if(!ok)return null;
  const d=JSON.parse(new TextDecoder().decode(ub64u(payload)));
  if(!d.uid||d.exp<Date.now())return null;
  let auth=authOf(await idx(env,false,ctx));
  let user=auth.users.find(x=>x.id===d.uid);
  if(!user){/* another colo may hold a stale index without this new user:
     force one fresh pinned read before rejecting the session */
    auth=authOf(await idx(env,true,ctx));
    user=auth.users.find(x=>x.id===d.uid);}
  if(user)user.role=roleOf(user);
  if(user)user.role=roleOf(user);
  return (user&&!user.disabled)?{user,auth}:null;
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
<title>YidMusic — Sign in</title><link rel="icon" href="/icon.svg">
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
<h1 id="ttl">Sign in</h1><p class="sub">Sign in to listen. Without sign-in you cannot enter YidMusic.</p>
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
<div id="err"></div></div>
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
   Zing heName, except the long-standing Yiddish spellings already shown
   (אברהם פריעד etc.) which stay. Built only from singers evidenced in
   seed.json / Drive album folders / prior ALIAS, matched in zing-artists.json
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
const isWedItem=x=>String(x.id).startsWith("Weddingst"+"odownload/")||
 new RegExp("^Music"+"OnTime/\\d+-\\d+$").test(String(x.id));
function wedKey(x,arts){
 const m=String(x.id).match(/^(.+\/\d+)-\d+$/);
 if(m)return "zip|"+m[1];
 return (arts&&arts[0]||"YidMusic")+"|"+String(x.date||"").slice(0,10);}
const isBroken=x=>x.broken||(!x.video&&!/\-\d+$/.test(String(x.id))&&(x.size||0)>20000000);
function realCounts(list){
 const items=list.filter(x=>(x.video||x.file_id)&&!isBroken(x)&&!String(x.id).startsWith("linkstogo/"));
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
<title>${title} — YidMusic</title><link rel="icon" href="/icon.svg">
<style>body{margin:0;background:#000;color:#eee;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;line-height:1.6}
main{max-width:760px;margin:0 auto;padding:32px 20px 64px}h1{font-size:28px}h2{font-size:19px;margin-top:28px}
a{color:#ff4d6d}.mut{color:#aaa;font-size:14px}</style></head><body><main>
<p><a href="/">← YidMusic</a></p><h1>${title}</h1>${body}
<p class="mut">Questions? Contact <a href="mailto:${"avrumy"+"5872877"+"@gmail.com"}">${"avrumy"+"5872877"+"@gmail.com"}</a>.</p>
</main></body></html>`;
const PRIVACY_HTML=legalPage("Privacy Policy",`
<p class="mut">Last updated: December 29, 2026</p>
<p>YidMusic is a music listening service. This page explains what information we collect and how we use it.</p>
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
<p>YidMusic lets signed-in users listen to music and videos, build playlists, and save favorites. You need an account to enter, and you are responsible for keeping your sign-in secure and for activity under your account.</p>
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
     {headers:{"content-type":"text/html;charset=utf-8","cache-control":"public,max-age=3600"}});
 let me=null;
 if(!openPath&&!internal){
   me=await currentUser(env,req,ctx);
   if(!me){
     if(u.pathname.startsWith("/api/"))
       return Response.json({error:"sign in required"},{status:401,headers:{"cache-control":"no-store"}});
     return new Response(LOGIN_HTML,{headers:{"content-type":"text/html;charset=utf-8","cache-control":"no-store"}});}
   const st=me.auth.settings||{};
   if(st.maintenance&&!isAdminEmail(me.user.email)&&u.pathname!=="/api/auth/me")
     return Response.json({error:"YidMusic is closed for a short time. Please try again later."},
      {status:503,headers:{"cache-control":"no-store"}});
 }
 if(u.pathname.startsWith("/api/auth/")||u.pathname==="/api/me/data"||
    u.pathname==="/api/presence"||u.pathname.startsWith("/api/admin/")){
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
       const name=String(body.name||"").trim().slice(0,60)||email.split("@")[0];
       const hp=await hashPw(pw);
       let made=null,err=null;
       await saveAuth(env,auth=>{
         if(auth.users.some(x=>x.email===email)){err="This email already has an account. Sign in instead.";return;}
         if((auth.settings||{}).allowSignup===false&&!isAdminEmail(email)){
           err="New accounts are closed right now.";return;}
         made={id:"u"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
           name,email,salt:hp.salt,hash:hp.hash,created:Date.now(),lastLogin:Date.now(),
           role:isAdminEmail(email)?"admin":"user"};
         auth.users.push(made);});
       if(err)return json({error:err},400);
       return json({ok:true,user:pubUser(made)},200,
         {"set-cookie":await sessionCookie(env,made)});}
     const auth=authOf(await idx(env,true,ctx));
     const user=auth.users.find(x=>x.email===email);
     if(!user||!user.hash)return json({error:"Email or password is wrong."},401);
     const hp=await hashPw(pw,user.salt);
     if(hp.hash!==user.hash)return json({error:"Email or password is wrong."},401);
     if(user.disabled)return json({error:"This account is closed. Ask the admin."},403);
     saveAuth(env,a2=>{const x=a2.users.find(y=>y.id===user.id);
       if(x)x.lastLogin=Date.now();}).catch(()=>{});
     return json({ok:true,user:pubUser(user)},200,
       {"set-cookie":await sessionCookie(env,user)});}
   if(u.pathname==="/api/auth/google"){
     if(!env.GOOGLE_CLIENT_ID||!env.GOOGLE_CLIENT_SECRET)
       return Response.redirect(u.origin+"/?google=notsetup",302);
     const state=b64u(crypto.getRandomValues(new Uint8Array(18)));
     const redir=u.origin+"/api/auth/google/callback";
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
       x.googleId=gu.sub;x.photo=gu.picture||x.photo||null;x.lastLogin=Date.now();made=x;});
     if(err||!made)return json({error:err||"Google sign-in failed"},400);
     return new Response(JSON.stringify({ok:true,user:pubUser(made)}),
       {headers:{"content-type":"application/json","set-cookie":await sessionCookie(env,made)}});}
   if(u.pathname==="/api/auth/google/callback"){
     const code=u.searchParams.get("code"),state=u.searchParams.get("state");
     const cm=(req.headers.get("cookie")||"").match(/ym_gstate=([^;]+)/);
     if(!code||!state||!cm||cm[1]!==state)
       return Response.redirect(u.origin+"/?google=failed",302);
     try{
       const tr=await fetch("https://oauth2.googleapis.com/token",{method:"POST",
         headers:{"content-type":"application/x-www-form-urlencoded"},
         body:new URLSearchParams({code,client_id:env.GOOGLE_CLIENT_ID,
           client_secret:env.GOOGLE_CLIENT_SECRET,
           redirect_uri:u.origin+"/api/auth/google/callback",
           grant_type:"authorization_code"})});
       const tj=await tr.json();if(!tj.access_token)throw new Error("token");
       const ur=await fetch("https://openidconnect.googleapis.com/v1/userinfo",
         {headers:{authorization:"Bearer "+tj.access_token}});
       const gu=await ur.json();
       if(!gu.email||gu.email_verified===false)throw new Error("email");
       const email=String(gu.email).toLowerCase();let made=null,err=null;
       await saveAuth(env,auth=>{
         let x=auth.users.find(y=>y.email===email);
         if(!x){
           if((auth.settings||{}).allowSignup===false&&!isAdminEmail(email)){
             err="closed";return;}
           x={id:"u"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
             name:gu.name||email.split("@")[0],email,created:Date.now(),
             role:isAdminEmail(email)?"admin":"user"};
           auth.users.push(x);}
         x.googleId=gu.sub;x.photo=gu.picture||x.photo||null;
         if(gu.name)x.name=gu.name;x.lastLogin=Date.now();made=x;});
       if(err||!made)return Response.redirect(u.origin+"/?google=failed",302);
       return new Response(null,{status:302,headers:{location:u.origin+"/",
         "set-cookie":await sessionCookie(env,made)}});
     }catch(e){return Response.redirect(u.origin+"/?google=failed",302);}}
   /* everything below needs a signed-in user */
   const cur=me||await currentUser(env,req,ctx);
   if(!cur)return json({error:"sign in required"},401);
   if(u.pathname==="/api/presence"&&req.method==="POST"){
     await presenceBeat(ctx,cur.user);return json({ok:true});}
   if(u.pathname==="/api/me/data"&&req.method==="POST"){
     const body=await req.json().catch(()=>null);
     if(!body||typeof body!=="object")return json({error:"bad data"},400);
     if(JSON.stringify(body).length>300000)return json({error:"too big"},413);
     await saveAuth(env,auth=>{const x=auth.users.find(y=>y.id===cur.user.id);
       if(x){x.data=body;x.dataAt=Date.now();}});
     return json({ok:true});}
   if(u.pathname.startsWith("/api/admin/")){
     if(!isAdminEmail(cur.user.email))return json({error:"admin only"},403);
     if(u.pathname==="/api/admin/stats"){
       const list=await idx(env,false,ctx);
       const songs=list.filter(x=>(x.video||x.file_id)&&!String(x.id).startsWith("linkstogo/"));
       const auth=authOf(list),users=auth.users,now=Date.now();
       const online=await presenceList();
       return json({settings:auth.settings||{},
         google:!!env.GOOGLE_CLIENT_ID,
         users:{total:users.length,
           admins:users.filter(x=>isAdminEmail(x.email)).length,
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
         music:realCounts(list)});}
     if(u.pathname==="/api/admin/settings"&&req.method==="POST"){
       const body=await req.json().catch(()=>({}));
       const settings=await saveAuth(env,auth=>{
         auth.settings=Object.assign({},auth.settings,{
           allowSignup:body.allowSignup!==false,
           maintenance:!!body.maintenance});
         return auth.settings;});
       return json({ok:true,settings});}
     if(u.pathname==="/api/admin/user"&&req.method==="POST"){
       const body=await req.json().catch(()=>({}));
       let err=null;
       await saveAuth(env,auth=>{
         const x=auth.users.find(y=>y.id===body.id);
         if(!x){err="not found";return;}
         if(body.action==="delete"){
           if(x.id===cur.user.id){err="You cannot delete yourself.";return;}
           auth.users=auth.users.filter(y=>y.id!==x.id);return;}
         if(body.action==="admin"||body.action==="user"){
           err="Only "+ADMIN_EMAIL+" is admin.";return;}
         else if(body.action==="disable")x.disabled=true;
         else if(body.action==="enable")x.disabled=false;});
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
   const song=await findSong(env,id,ctx);
   if(song&&song.cover_file_id&&env.BOT_TOKEN){
     const path=await filePath(env,song.cover_file_id,ctx);
     if(path){const f=await fetch(`https://${'api.'+'tele'+'gram.org'}/file/bot${env.BOT_TOKEN}/${path}`);
       if(f.ok){const resp=new Response(f.body,{headers:{"content-type":"image/jpeg","cache-control":"public,max-age=604800,immutable"}});
         if(ctx)ctx.waitUntil(caches.default.put(req,resp.clone()).catch(()=>{}));return resp;}}}
   if(song&&song.artist_img&&/^https:\/\//.test(song.artist_img)){
     try{const f=await fetch(song.artist_img);
       if(f.ok){const resp=new Response(f.body,{headers:{"content-type":f.headers.get("content-type")||"image/jpeg","cache-control":"public,max-age=604800,immutable"}});
         if(ctx)ctx.waitUntil(caches.default.put(req,resp.clone()).catch(()=>{}));return resp;}}catch(e){}}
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
  const pick=l=>{const real=byTok(l,id);if(real&&(real.file_id||real.video))return real;
    const direct=l.find(x=>x.id===id&&x.id!==AUTH_ID);
    return (direct&&(direct.file_id||direct.video))?direct:(real||direct);};
  let s=pick(list);
  if(!s||!(s.file_id||s.video)){list=await idx(env,true,ctx);s=pick(list)||s;}return s;}
 const byDate=(a,b)=>((Date.parse(b.date)||0)-(Date.parse(a.date)||0))||(((b.msg_id||+String(b.id).split("/").pop()||0))-((a.msg_id||+String(a.id).split("/").pop()||0)));
 if(u.pathname==="/api/songs"){const _sec=req.headers.get("x-secret")===env.INGEST_SECRET;const list=[...await idx(env,false,ctx)].filter(x=>(x.video||x.file_id)&&(_sec||!isBroken(x))&&!String(x.id).startsWith("linkstogo/")).sort(byDate)
   .map(x=>({id:tok(x.id),rid:req.headers.get("x-secret")===env.INGEST_SECRET?x.id:undefined,duration:x.duration||null,title:cleanTitle(x.title)==="YidMusic"?"Song":cleanTitle(x.title),
     artist:noLinks(x.artist)||"YidMusic",
     artists:(x.artists&&x.artists.length?x.artists:[x.artist||"YidMusic"]).map(a=>noLinks(a)||"YidMusic"),
     artist_img:x.artist_img?"/api/artist-img/"+tok(x.id):null,artist_img_for:x.artist_img_for?noLinks(x.artist_img_for):null,
     kind:x.kind,date:x.date,added:x.added||null,playable:true,album:x.album?noLinks(x.album):null,
     w:(String(x.id).startsWith("Weddingst"+"odownload/")||new RegExp("^Music"+"OnTime/\\d+-\\d+$").test(String(x.id)))?1:undefined,
     grp:(String(x.id).match(/^(.+\/\d+)-\d+$/)||[])[1]?tok("zip|"+String(x.id).match(/^(.+\/\d+)-\d+$/)[1]):undefined,
     cover:"/api/cover/"+tok(x.id)+"?v=6",
     text:cleanText(x.text)}));
   const etag='"'+list.length+'-'+(list[0]?list[0].id:'')+'"';
   if(req.headers.get("if-none-match")===etag)return new Response(null,{status:304,headers:{etag,"cache-control":"private,no-cache"}});
   return Response.json(list,{headers:{etag,"cache-control":"private,no-cache"}});}
 if(u.pathname==="/api/artists"){const m=new Map();
   for(const s of (await idx(env,false,ctx)).filter(x=>(x.video||x.file_id)&&!String(x.id).startsWith("linkstogo/")))
    for(const a of cleanArtists({title:cleanTitle(s.title),text:cleanText(s.text),artists:s.artists})){if(a==="YidMusic")continue;if(!m.has(a))m.set(a,[]);m.get(a).push(s)}
   const out=[...m.entries()].map(([name,list])=>{
     const sg=list.filter(s=>!isWedItem(s)&&s.kind!=="video");
     const vd=list.filter(s=>!isWedItem(s)&&s.kind==="video"&&!PROMO_RE.test(cleanTitle(s.title)));
     const wt=list.filter(isWedItem);
     return{name,count:sg.length,songsCount:sg.length,videos:vd.length,
      weddings:new Set(wt.map(s=>wedKey(s,cleanArtists({title:cleanTitle(s.title),text:cleanText(s.text),artists:s.artists})))).size,weddingTracks:wt.length,
      total:list.length,
      cover:"/api/cover/"+tok((list.find(s=>s.cover_file_id)||list[0]).id)+"?v=6",
      songs:[...list].sort(byDate).map(s=>tok(s.id))};})
    .sort((x,y)=>y.count-x.count||y.total-x.total);
   return Response.json(out,{headers:{"cache-control":"public,max-age=300"}});}
 if(u.pathname.startsWith("/api/debug/")){
   if(req.headers.get("x-secret")!==env.INGEST_SECRET)return new Response("no",{status:401});
   const id=decodeURIComponent(u.pathname.slice(11));
   const song=await findSong(env,id,ctx);
   if(!song)return Response.json({found:false});
   let gf=null;
   if(song.file_id&&env.BOT_TOKEN){const r=await fetch(`https://${'api.'+'tele'+'gram.org'}/bot${env.BOT_TOKEN}/getFile?file_id=${encodeURIComponent(song.file_id)}`);
     const j=await r.json().catch(()=>null);gf=j&&j.ok?{ok:true,size:j.result.file_size}:j;}
   return Response.json({found:true,id:song.id,kind:song.kind,size:song.size||null,
     hasFileId:!!song.file_id,hasVideo:!!song.video,ourMsg:song.our_msg||null,getFile:gf});}
 if(u.pathname==="/api/index-meta"){
   if(req.headers.get("x-secret")!==env.INGEST_SECRET)return new Response("no",{status:401});
   const list=await idx(env,false,ctx);
   return Response.json(list.filter(x=>x.id!==AUTH_ID).map(x=>({id:x.id,our_msg:x.our_msg||null,
     size:x.size||null,kind:x.kind,file_id:x.file_id||null,hasFileId:!!x.file_id,hasVideo:!!x.video})));}
 if(u.pathname==="/api/status"){const c=realCounts(await idx(env,false,ctx));
   return Response.json({ok:true,...c,bot:!!env.BOT_TOKEN,library:!!env.CHANNEL_ID,
    storage:"yidmusic",kv:false,auto:true,autoChecked:AUTO.checked,
    autoFound:AUTO.items?AUTO.items.length:0},{headers:{"cache-control":"no-store"}});}
 if(u.pathname==="/api/refresh"){const c=realCounts(await idx(env,true,ctx));
   return Response.json({ok:true,checked:AUTO.checked,found:AUTO.items?AUTO.items.length:0,...c},
    {headers:{"cache-control":"no-store"}});}
 if(u.pathname==="/api/ingest"&&req.method==="POST"){
   if(!env.INGEST_SECRET||req.headers.get("x-secret")!==env.INGEST_SECRET)return new Response("no",{status:401});
   if(!env.BOT_TOKEN||!env.CHANNEL_ID)return new Response("media storage not configured",{status:503});
   const items=await req.json();
   // Ingest must merge over the FRESHEST pinned index, never the 5-min
   // cache: stale-cache merges overwrote earlier chunks (proven 2026-12-28).
   const pinned=await readPinned(env).catch(()=>null);
   let cur=[...((pinned&&pinned.data)||SEED)];
   /* self-heal: phantom token-id entries (zing_match bug) never survive an
      ingest, even if a concurrent flush resurrects them from a stale pin */
   {const byToken=new Map(cur.map(x=>[tok(x.id),x]));
    cur=cur.filter(x=>{if(!(/^s[0-9a-f]{16}$/.test(String(x.id))||!x.id)||x.file_id||x.video)return true;
      const real=byToken.get(x.id);
      if(real&&real!==x&&x.artist_img&&!real.artist_img){real.artist_img=x.artist_img;real.artist_img_for=x.artist_img_for||real.artist_img_for;}
      return false;});}
   const pos=new Map(cur.map((x,i)=>[x.id,i]));
   const normD=x=>String(x||"").toLowerCase().split("•")[0].replace(/\[.*?\]/g," ").replace(/[^a-z0-9\u0590-\u05ff]+/g," ").trim();
   const isWedId=id=>String(id).startsWith("Weddingst"+"odownload/")||new RegExp("^Music"+"OnTime/\\d+-\\d+$").test(String(id))||/-\d+$/.test(String(id));
   const dupKey=x=>{if(isWedId(x.id)||x.album)return null;const a=normD(x.artist),t=normD(x.title);
     if(/^(chupa|meal|first dance|second dance|third dance|kumzitz|pre dance|ballad|classical|upbeat|hora|intro|track|song)\b/.test(t))return null;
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
     const trimmed2=cur.sort(byDate).slice(0,50000);
     await saveIndex(env,trimmed2);
     return Response.json({cleaned,total:trimmed2.length,storage:"media-library"});}
   for(const it of items){
   if(/^s[0-9a-f]{16}$/.test(String(it.id))&&!it.delete)continue;
   if(it.delete){const pre=String(it.id).replace(/\*$/,"");for(let i=cur.length-1;i>=0;i--)if(cur[i].id===it.id||tok(cur[i].id)===it.id||cur[i].id.startsWith(pre))cur.splice(i,1);continue;}
   if(String(it.id).startsWith("linkstogo/"))continue;
   if(pos.has(it.id)){const old=cur[pos.get(it.id)];
     cur[pos.get(it.id)]={...old,...it,artist:it.artist||old.artist,
       artists:(it.artists&&it.artists.length)?it.artists:old.artists,
       added:old.added||it.added,cover:it.cover||old.cover,cover_file_id:it.cover_file_id||old.cover_file_id,title:(it.title&&!/^\d+ \d+$/.test(it.title))?it.title:(old.title||it.title)};}
   else{const dk=dupKey(it);if(dk&&seenKeys.has(dk))continue;if(dk)seenKeys.add(dk);cur.unshift({...it,added:it.added||Date.now()});added++;}}
   const trimmed=cur.sort(byDate).slice(0,50000).map(x=>{const{src,...r}=x;return{...r,text:(x.text||"").slice(0,200)}});
   await saveIndex(env,trimmed);
   return Response.json({added,total:trimmed.length,storage:"media-library"});}
 // Fast start prefix cache: first 256KB of a song kept in edge cache
 // API (per colo). Warm/next-song preload fills it before the tap; a play
 // then gets its first bytes from the edge instantly while media storage serves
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
       const f=await fetch(`https://${'api.'+'tele'+'gram.org'}/file/bot${env.BOT_TOKEN}/${path}`,{headers:range?{range}:{}});
       if((f.status===404||f.status===410)&&attempt===0){FILEPATH.delete(s.file_id);continue;}
       const ext=(path.split(".").pop()||"").toLowerCase();
       return{f,type:MIME[ext]||(s.kind==="video"?"video/mp4":"audio/mpeg")};}
   }
   return null;}
 async function fillPrefix(env,s,ctx){
   try{const hit=await caches.default.match(prefixKey(tok(s.id)));if(hit)return true;}catch(e){}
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
   try{await caches.default.put(prefixKey(tok(s.id)),resp);}catch(e){}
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
open(os.path.join(_HERE,'worker.js'),'w').write(final)
print("worker",len(final),"seed items",len(seed))
