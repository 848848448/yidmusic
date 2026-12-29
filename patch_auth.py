#!/usr/bin/env python3
"""Add sign-in gate + sign up + Google + admin settings/stats to YidMusic.
Owner orders 2026-12-29 00:39-00:41 EST: admin settings, sign in, sign up,
Google sign in; without sign in cannot enter at all; admin sees who is
online now, how many signed up, all stats.
Storage stays NO KV / NO D1: users+admin settings live in a special
__auth__ entry inside the same pinned media-library index; ingest
preserves it. Passwords PBKDF2-hashed; session = HMAC cookie.
"""
import pathlib, os
H = pathlib.Path(os.path.dirname(os.path.abspath(__file__)))
b = (H/'build.py').read_text()
a = (H/'app.html').read_text()
assert '__auth__' not in b

AUTH_JS = r'''
/* ---------- accounts: sign in / sign up / Google / admin ----------
   NO KV, NO D1: users + admin settings live in a special __auth__ entry
   inside the same pinned media-library index (ingest preserves it,
   /api/songs filters it out). Passwords are PBKDF2 hashes, never plain.
   Session cookie is HMAC-signed with the worker secrets. Without sign-in
   nobody enters: / serves only the sign-in page and every /api/* except
   auth + status (counts only, for the watchdog) answers 401. Internal
   scripts (copier/dedupe) pass x-secret and keep working. */
const AUTH_ID="__auth__";
const OWNER_EMAILS=["yeshiva315"+"@gmail.com","avrumy"+"5872877"+"@gmail.com","avrumy500"+"@gmail.com"];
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
  const auth=authOf(await idx(env,false,ctx));
  const user=auth.users.find(x=>x.id===d.uid);
  return (user&&!user.disabled)?{user,auth}:null;
 }catch(e){return null;}}
const pubUser=u=>u?{id:u.id,name:u.name,email:u.email,role:u.role||"user",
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
'''

# insert auth code before export default
b = b.replace("export default{async fetch(req,env,ctx){",
              AUTH_JS + "\nexport default{async fetch(req,env,ctx){", 1)

GATE = r'''
 /* sign-in gate: without sign-in nobody enters at all */
 const internal=!!env.INGEST_SECRET&&req.headers.get("x-secret")===env.INGEST_SECRET;
 const openPath=u.pathname==="/icon.svg"||u.pathname==="/manifest.json"||u.pathname==="/sw.js"||
  u.pathname==="/api/status"||u.pathname.startsWith("/api/auth/");
 let me=null;
 if(!openPath&&!internal){
   me=await currentUser(env,req,ctx);
   if(!me){
     if(u.pathname.startsWith("/api/"))
       return Response.json({error:"sign in required"},{status:401,headers:{"cache-control":"no-store"}});
     return new Response(LOGIN_HTML,{headers:{"content-type":"text/html;charset=utf-8","cache-control":"no-store"}});}
   const st=me.auth.settings||{};
   if(st.maintenance&&me.user.role!=="admin"&&u.pathname!=="/api/auth/me")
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
       google:!!(env.GOOGLE_CLIENT_ID&&env.GOOGLE_CLIENT_SECRET),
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
         if((auth.settings||{}).allowSignup===false&&auth.users.length){
           err="New accounts are closed right now.";return;}
         made={id:"u"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
           name,email,salt:hp.salt,hash:hp.hash,created:Date.now(),lastLogin:Date.now(),
           role:(!auth.users.length||OWNER_EMAILS.includes(email))?"admin":"user"};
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
           if((auth.settings||{}).allowSignup===false&&auth.users.length){
             err="closed";return;}
           x={id:"u"+Date.now().toString(36)+Math.random().toString(36).slice(2,8),
             name:gu.name||email.split("@")[0],email,created:Date.now(),
             role:(!auth.users.length||OWNER_EMAILS.includes(email))?"admin":"user"};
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
     if(cur.user.role!=="admin")return json({error:"admin only"},403);
     if(u.pathname==="/api/admin/stats"){
       const list=await idx(env,false,ctx);
       const songs=list.filter(x=>(x.video||x.file_id)&&!String(x.id).startsWith("linkstogo/"));
       const auth=authOf(list),users=auth.users,now=Date.now();
       const online=await presenceList();
       return json({settings:auth.settings||{},
         google:!!(env.GOOGLE_CLIENT_ID&&env.GOOGLE_CLIENT_SECRET),
         users:{total:users.length,
           admins:users.filter(x=>x.role==="admin").length,
           disabled:users.filter(x=>x.disabled).length,
           google:users.filter(x=>x.googleId).length,
           password:users.filter(x=>x.hash).length,
           today:users.filter(x=>now-(x.created||0)<86400000).length,
           week:users.filter(x=>now-(x.created||0)<7*86400000).length,
           month:users.filter(x=>now-(x.created||0)<30*86400000).length,
           onlineNow:online.length},
         online,
         people:[...users].sort((x,y)=>(y.created||0)-(x.created||0)).map(x=>({
           id:x.id,name:x.name,email:x.email,role:x.role||"user",
           disabled:!!x.disabled,google:!!x.googleId,created:x.created||null,
           lastLogin:x.lastLogin||null,
           online:online.some(o=>o.id===x.id)})),
         music:{songs:songs.length,
           audio:songs.filter(x=>x.kind!=="video").length,
           videos:songs.filter(x=>x.kind==="video").length,
           weddings:new Set(songs.filter(x=>String(x.id).startsWith("Weddingst"+"odownload/")||
             new RegExp("^Music"+"OnTime/\\d+-\\d+$").test(String(x.id)))
             .map(x=>(String(x.id).match(/^(.+\/\d+)-\d+$/)||[])[1]||x.id)).size,
           weddingTracks:songs.filter(x=>String(x.id).startsWith("Weddingst"+"odownload/")||
             new RegExp("^Music"+"OnTime/\\d+-\\d+$").test(String(x.id))).length,
           artists:new Set(songs.flatMap(x=>x.artists&&x.artists.length?x.artists:["YidMusic"])).size,
           newest:songs.length?[...songs].sort(byDate)[0].date:null}});}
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
         if(body.action==="admin")x.role="admin";
         else if(body.action==="user"){
           if(x.id===cur.user.id){err="You cannot remove your own admin.";return;}
           x.role="user";}
         else if(body.action==="disable")x.disabled=true;
         else if(body.action==="enable")x.disabled=false;});
       if(err)return json({error:err},400);
       return json({ok:true});}
     return json({error:"not found"},404);}
   return json({error:"not found"},404);
 }
'''
anchor = ' const u=new URL(req.url);\n'
assert anchor in b
b = b.replace(anchor, anchor + GATE, 1)
# SW bump so signed-out phones drop the old shell cache
b = b.replace('yidmusic-shell-v21', 'yidmusic-shell-v22')
# findSong must never serve the auth entry
b = b.replace('let s=list.find(x=>x.id===id)||byTok(list,id);',
              'let s=list.find(x=>x.id===id&&x.id!==AUTH_ID)||byTok(list,id);')
(H/'build.py').write_text(b)

# ---------------- app.html ----------------
# avatar button gets an id so we can show the signed-in person
a = a.replace('<button class="avatar" data-act="account" aria-label="Account">A</button>',
              '<button class="avatar" data-act="account" aria-label="Account" id="acctBtn">A</button>', 1)
# account state + sync, right after saveAll definition
old_save = """const saveAll=()=>{store.set('liked',[...liked]);store.set('disliked',[...disliked]);store.set('history',history);
 store.set('playlists',playlists);store.set('recent',recent);store.set('downloads',[...downloads]);
 store.set('followed',[...followed]);store.set('comments',comments);store.set('settings',settings);
 store.set('notInterested',[...notInterested]);store.set('savedLib',[...savedLib])};"""
assert old_save in a
a = a.replace(old_save, old_save + """
/* signed-in account: library syncs to the account, presence heartbeat
   lets the admin see who is online now */
let ME=null,_syncT=0,_syncing=false;
function syncAccount(){if(!ME||_syncing)return;clearTimeout(_syncT);
 _syncT=setTimeout(()=>{fetch('/api/me/data',{method:'POST',
  headers:{'content-type':'application/json'},
  body:JSON.stringify({liked:[...liked],disliked:[...disliked],history,playlists,
   followed:[...followed],savedLib:[...savedLib],notInterested:[...notInterested],
   settings,comments})}).catch(()=>{})},2500);}
const _saveAllLocal=saveAll;
saveAll=()=>{_saveAllLocal();syncAccount()};""", 1)
# saveAll was const -> make it let
a = a.replace("const saveAll=()=>{store.set('liked'", "let saveAll=()=>{store.set('liked'", 1)

# account sheet: real user + admin + sign out
old_acct = """function accountSheet(){
 sheet(`<div class="shead"><span class="avatar" style="width:56px;height:56px;font-size:24px">A</span>
  <div><div class="t">Avrumy</div><div class="a">YidMusic • ${SONGS.length} songs • ${playable().length} playable</div></div></div>`
 +srow('library','Your library','go','data-v="library"')
 +srow('up','Liked music','openList','data-k="liked"',liked.size+' songs')
 +srow('download','Downloads','openList','data-k="downloads"',downloads.size+' songs')
 +srow('history','History','openList','data-k="history"',history.length+' songs')
 +srow('settings','Settings','settings','')
 +srow('comment','Help & feedback','feedback','')
 +srow('note','About','about',''));
}"""
assert old_acct in a
new_acct = """function accountSheet(){
 const nm=ME?ME.name:'Avrumy',em=ME?ME.email:'';
 sheet(`<div class="shead">${ME&&ME.photo?`<img src="${esc(ME.photo)}" style="width:56px;height:56px;border-radius:50%;object-fit:cover" alt="">`:`<span class="avatar" style="width:56px;height:56px;font-size:24px">${esc((nm[0]||'A').toUpperCase())}</span>`}
  <div><div class="t">${esc(nm)}${ME&&ME.role==='admin'?' • Admin':''}</div><div class="a">${esc(em)}</div></div></div>`
 +srow('library','Your library','go','data-v="library"')
 +srow('up','Liked music','openList','data-k="liked"',liked.size+' songs')
 +srow('download','Downloads','openList','data-k="downloads"',downloads.size+' songs')
 +srow('history','History','openList','data-k="history"',history.length+' songs')
 +srow('settings','Settings','settings','')
 +(ME&&ME.role==='admin'?srow('chart','Admin settings','admin','', 'Online now, sign-ups, all stats'):'')
 +srow('comment','Help & feedback','feedback','')
 +srow('note','About','about','')
 +srow('close','Sign out','signOut',''));
}
async function adminSheet(){
 sheet('<h3>Admin settings</h3><div class="empty">Loading…</div>');
 let d;try{const r=await fetch('/api/admin/stats');d=await r.json();
  if(!r.ok)throw new Error(d.error||r.status);}catch(e){
  sheet('<h3>Admin settings</h3><div class="empty">'+esc(e.message)+'</div>');return;}
 const u=d.users,m=d.music,st=d.settings||{};
 const stat=(label,val)=>`<div style="flex:1;min-width:30%;background:#1a1a1a;border-radius:14px;padding:14px">
   <div style="font-size:24px;font-weight:700">${val}</div><div class="mut">${label}</div></div>`;
 const when=t=>t?new Date(t).toLocaleDateString():'—';
 sheet(`<div class="setpage"><h3 style="font-size:20px;color:#fff;text-transform:none;letter-spacing:0">Admin settings</h3>
 <h3>Online now (${u.onlineNow})</h3>`
 +(d.online.length?d.online.map(o=>`<div class="srow"><span style="width:10px;height:10px;border-radius:50%;background:#2ecc71;flex:none"></span>
   <span>${esc(o.name)}<div class="mut">${esc(o.email)}</div></span></div>`).join('')
  :'<div class="empty" style="padding:18px">Nobody online right now</div>')
 +`<h3>Sign-ups</h3><div style="display:flex;flex-wrap:wrap;gap:10px;padding:6px 20px">
   ${stat('Signed up',u.total)}${stat('Today',u.today)}${stat('This week',u.week)}
   ${stat('This month',u.month)}${stat('With Google',u.google)}${stat('Admins',u.admins)}</div>
 <h3>Music</h3><div style="display:flex;flex-wrap:wrap;gap:10px;padding:6px 20px">
   ${stat('Songs',m.songs)}${stat('Artists',m.artists)}${stat('Videos',m.videos)}
   ${stat('Weddings',m.weddings)}${stat('Wedding tracks',m.weddingTracks)}${stat('Audio',m.audio)}</div>
 <h3>Settings</h3>`
 +`<button class="srow" data-act="adminToggle" data-k="allowSignup"><span>Allow new sign-ups<div class="mut">People can create an account</div></span><span class="switch ${st.allowSignup!==false?'on':''}"></span></button>`
 +`<button class="srow" data-act="adminToggle" data-k="maintenance"><span>Close YidMusic<div class="mut">Only admin can enter</div></span><span class="switch ${st.maintenance?'on':''}"></span></button>`
 +`<div class="srow"><span>Google sign-in<div class="mut">${d.google?'On':'Not set up yet'}</div></span></div>`
 +`<h3>People (${d.people.length})</h3>`
 +d.people.map(p=>`<div class="srow" style="align-items:flex-start">
   <span style="width:10px;height:10px;border-radius:50%;margin-top:6px;flex:none;background:${p.online?'#2ecc71':'#444'}"></span>
   <span style="flex:1">${esc(p.name)}${p.role==='admin'?' • Admin':''}${p.disabled?' • Closed':''}
   <div class="mut">${esc(p.email)}${p.google?' • Google':''} • joined ${when(p.created)} • last in ${when(p.lastLogin)}</div></span>
   <button class="dots" data-act="adminUser" data-id="${esc(p.id)}" data-n="${esc(p.name)}">${ic('dots')}</button></div>`).join('')
 +'</div>');
 window._adminSettings=st;
}"""
a = a.replace(old_acct, new_acct, 1)

# settings sheet: account + admin rows at top
a = a.replace(""" sheet(`<div class="setpage"><h3 style="font-size:20px;color:#fff;text-transform:none;letter-spacing:0">Settings</h3>`
 +`<h3>General</h3>`""",
""" sheet(`<div class="setpage"><h3 style="font-size:20px;color:#fff;text-transform:none;letter-spacing:0">Settings</h3>`
 +`<h3>Account</h3>`
 +(ME?srow('person',ME.name,'account','',ME.email+(ME.role==='admin'?' • Admin':'')):'')
 +(ME&&ME.role==='admin'?srow('chart','Admin settings','admin','','Online now, sign-ups, all stats'):'')
 +srow('close','Sign out','signOut','')
 +`<h3>General</h3>`""", 1)

# handlers
a = a.replace("  case 'account':accountSheet();break;",
"""  case 'account':accountSheet();break;
  case 'admin':adminSheet();break;
  case 'adminToggle':{const st=Object.assign({},window._adminSettings);
    st[el.dataset.k]=!(st[el.dataset.k]!==false&&el.dataset.k==='allowSignup'?true:!!st[el.dataset.k]);
    if(el.dataset.k==='allowSignup')st.allowSignup=!(window._adminSettings.allowSignup!==false);
    fetch('/api/admin/settings',{method:'POST',headers:{'content-type':'application/json'},
     body:JSON.stringify(st)}).then(()=>adminSheet()).catch(()=>toast('Could not save'));break}
  case 'adminUser':{const uid=id,un=el.dataset.n;
    sheet(`<h3>${esc(un)}</h3>`
     +srow('check','Make admin','adminUserDo',`data-id="${esc(uid)}" data-v="admin"`)
     +srow('person','Remove admin','adminUserDo',`data-id="${esc(uid)}" data-v="user"`)
     +srow('close','Close account','adminUserDo',`data-id="${esc(uid)}" data-v="disable"`)
     +srow('check','Open account','adminUserDo',`data-id="${esc(uid)}" data-v="enable"`)
     +srow('trash','Delete account','adminUserDo',`data-id="${esc(uid)}" data-v="delete"`));break}
  case 'adminUserDo':fetch('/api/admin/user',{method:'POST',
    headers:{'content-type':'application/json'},
    body:JSON.stringify({id,action:v})}).then(async r=>{const j=await r.json().catch(()=>({}));
     if(!r.ok)toast(j.error||'Could not save');adminSheet()}).catch(()=>toast('Could not save'));break;
  case 'signOut':fetch('/api/auth/signout',{method:'POST'}).catch(()=>{}).finally(async()=>{
    try{if(window.caches){for(const k of await caches.keys())
      if(k.startsWith('yidmusic-shell'))await caches.delete(k);}}catch(e){}
    location.replace('/')});break;""", 1)

# init: load account, merge synced library, heartbeat
a = a.replace("buildPlayer();nav();initGestures();",
"""buildPlayer();nav();initGestures();
fetch('/api/auth/me').then(r=>r.json()).then(j=>{
 if(!j.user){location.replace('/');return;}
 ME=j.user;
 const btn=$('#acctBtn');
 if(ME.photo)btn.innerHTML='<img src="'+esc(ME.photo)+'" style="width:32px;height:32px;border-radius:50%;object-fit:cover" alt="">';
 else btn.textContent=(ME.name[0]||'A').toUpperCase();
 if(j.data){_syncing=true;const d=j.data;
  const uni=(set,arr)=>{for(const x of (arr||[]))set.add(x)};
  uni(liked,d.liked);uni(disliked,d.disliked);uni(followed,d.followed);
  uni(savedLib,d.savedLib);uni(notInterested,d.notInterested);
  for(const p of (d.playlists||[])){const ex=playlists.find(x=>x.name===p.name);
   if(ex)ex.ids=[...new Set([...ex.ids,...(p.ids||[])])];else playlists.push(p);}
  if(d.settings)Object.assign(settings,d.settings);
  if(d.comments)Object.assign(comments,d.comments);
  _saveAllLocal();_syncing=false;nav();}
 const beat=()=>fetch('/api/presence',{method:'POST'}).catch(()=>{});
 beat();setInterval(beat,30000);
 document.addEventListener('visibilitychange',()=>{if(!document.hidden)beat()});
}).catch(()=>{});""", 1)
(H/'app.html').write_text(a)
print('patched build.py + app.html')
