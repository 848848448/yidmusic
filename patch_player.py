#!/usr/bin/env python3
"""SW v25: player like YouTube Music + broken-song retry + no YidMusic
names/covers text + Samples recent only + history only when really played
+ wedding tracks never deduped away + copier much faster (parallel zip
uploads, one cover upload per album, real-id existing check, no redundant
full pass) + Google ID-token endpoint (client ID only, no secret needed).
Owner video 2026-12-29 00:58 EST + "why music upload terrible slow"."""
import re, shutil

def patch(path, pairs):
    s = open(path).read(); orig = s
    for old, new in pairs:
        n = s.count(old)
        assert n >= 1, f"{path}: NOT FOUND: {old[:110]!r}"
        s = s.replace(old, new)
    if s != orig:
        shutil.copy(path, path + ".bak14")
        open(path, "w").write(s)
    print(path, "patched", len(pairs))

APP = [
 # --- player fits one screen like YouTube Music ---
 ("#stage.song{aspect-ratio:1;width:min(calc(100% - 32px),430px);max-height:none;margin:10px auto 4px;border-radius:12px;overflow:hidden}",
  "#stage.song{aspect-ratio:1;width:min(calc(100% - 32px),340px,40dvh);max-height:none;margin:6px auto 2px;border-radius:12px;overflow:hidden}"),
 (".ptitle{font-size:24px;font-weight:700;margin:16px 16px 3px;letter-spacing:-.3px;line-height:1.2}",
  ".ptitle{font-size:22px;font-weight:700;margin:12px 16px 2px;letter-spacing:-.3px;line-height:1.2;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;unicode-bidi:plaintext}"),
 (".partist{color:var(--mut);margin:0 16px 16px;font-size:15.5px;text-align:left}",
  ".partist{color:var(--mut);margin:0 16px 12px;font-size:15.5px;text-align:left;unicode-bidi:plaintext}"),
 (".controls{display:flex;align-items:center;justify-content:space-between;padding:22px 22px 8px;max-width:520px;margin:0 auto}",
  ".controls{display:flex;align-items:center;justify-content:space-between;padding:12px 22px 2px;max-width:520px;margin:0 auto}"),
 (".tabs{display:flex;gap:36px;padding:18px 16px 0;",
  ".tabs{display:flex;gap:36px;padding:10px 16px 0;"),
 (".phead{display:flex;justify-content:space-between;align-items:center;padding:8px 8px 0}",
  ".phead{display:grid;grid-template-columns:48px 1fr 48px;align-items:center;padding:4px 8px 0}.phead .toggle{margin:0}"),
 # toggle in the head (YT Music), order: cover, title, artist, actions, seek, controls
 (""" <div class="phead"><button class="tbtn" data-act="closePlayer" aria-label="Close player">${ic('chevD')}</button>
  <button class="tbtn" data-act="playerMenu" aria-label="More">${ic('dots')}</button></div>""",
  """ <div class="phead"><button class="tbtn" data-act="closePlayer" aria-label="Close player">${ic('chevD')}</button>
  <div class="toggle" id="modeToggle"><div><button id="tgSong" data-act="setMode" data-v="song">Song</button>
  <button id="tgVideo" data-act="setMode" data-v="video">Video</button></div></div>
  <button class="tbtn" data-act="playerMenu" aria-label="More">${ic('dots')}</button></div>"""),
 (""" <div class="seek"><span id="ct">0:00</span><input id="seek" type="range" min="0" max="1000" value="0" aria-label="Seek"><span id="dur">0:00</span></div>
 <div class="toggle" id="modeToggle"><div><button id="tgSong" data-act="setMode" data-v="song">Song</button>
  <button id="tgVideo" data-act="setMode" data-v="video">Video</button></div></div>
 <div class="ptitle" id="pTitle"></div>
 <button class="partist" id="pArtist" data-act="artistCur"></button>
 <div class="actions" id="pActions"></div>""",
  """ <div class="ptitle" id="pTitle"></div>
 <button class="partist" id="pArtist" data-act="artistCur"></button>
 <div class="actions" id="pActions"></div>
 <div class="seek"><span id="ct">0:00</span><input id="seek" type="range" min="0" max="1000" value="0" aria-label="Seek"><span id="dur">0:00</span></div>"""),
 # duration shows as soon as metadata lands (was stuck 0:00 by the throttle)
 ("m.ontimeupdate=upd;m.onloadedmetadata=upd;",
  "m.ontimeupdate=upd;m.onloadedmetadata=()=>{_updT=0;upd()};m.ondurationchange=()=>{_updT=0;upd()};"),
 ("$('#ct').textContent=fmt(m.currentTime);$('#dur').textContent=fmt(m.duration);",
  "$('#ct').textContent=fmt(m.currentTime);$('#dur').textContent=fmt(isFinite(m.duration)&&m.duration>0?m.duration:(cur&&cur.duration));"),
 # broken song: retry once fresh before skipping/marking bad
 ("""function songFailed(){
 if(!cur||window._failing===cur.id)return;window._failing=cur.id;""",
  """function songFailed(){
 if(!cur||window._failing===cur.id)return;
 const m=media();
 if(!window._retried||window._retried!==cur.id){window._retried=cur.id;
  const at=m.currentTime||0;m.src='/api/stream/'+encodeURIComponent(cur.id)+'?r='+Date.now();
  m.play().then(()=>{if(at>1)m.currentTime=at}).catch(()=>{});
  clearTimeout(window._stallT);
  window._stallT=setTimeout(()=>{if(cur&&m.paused&&m.readyState<2&&!m.ended)songFailed()},12000);
  return;}
 window._failing=cur.id;"""),
 ("if(m.paused)m.play().catch(()=>toast('Could not play. Try again.'));else m.pause();",
  "if(m.paused)m.play().catch(()=>{m.load();m.play().catch(()=>toast('Could not play. Try again.'))});else m.pause();"),
 # history only when a song really plays, not on every tap/failed skip
 ("if(!opts.noHistory&&!settings.pauseHist)history=[s.id,...history.filter(x=>x!==s.id)].slice(0,60);saveAll();",
  "/* history is added in onplaying, only for songs that really play */"),
 ("m.onplaying=()=>{clearTimeout(window._stallT);window._failN=0;updatePlay();warmNext();saveState()};",
  "m.onplaying=()=>{clearTimeout(window._stallT);window._failN=0;window._retried=null;"
  "if(!settings.pauseHist&&history[0]!==s.id){history=[s.id,...history.filter(x=>x!==s.id)].slice(0,60);saveAll()}"
  "updatePlay();warmNext();saveState()};"),
 # no "YidMusic" as a song title or singer name anywhere
 ("t=t.replace(/\\s+/g,' ').trim()||'YidMusic';",
  "if(!t||/^yidmusic$/i.test(t))t=((s.text||'').split('\\n').map(x=>noLinks(x)).find(x=>x&&x.length>2&&!/^yidmusic$/i.test(x))||'Song').slice(0,80);\n t=t.replace(/\\s+/g,' ').trim();"),
 ("const realArtist=s=>s.artist&&s.artist!=='YidMusic';",
  "const realArtist=s=>s.artist&&s.artist!=='YidMusic'&&s.artist!=='Unknown artist';"),
 ("for(const s of SONGS)for(const a of s.artists){if(a==='YidMusic')continue;",
  "for(const s of SONGS)for(const a of s.artists){if(a==='YidMusic'||a==='Unknown artist')continue;"),
 ("if(s.artist==='YidMusic')continue;const k=s.artist+'|'",
  "if(!realArtist(s))continue;const k=s.artist+'|'"),
 # Samples: recent music videos only, newest first (no 2019 / non-music)
 ("const videoCand=()=>sorted(playable().filter(x=>x.hasVideo&&!isWedding(x)&&x.artist!=='YidMusic'&&!promoRe.test(x.name)&&vokCache[x.id]!==0));",
  "const videoCand=()=>sorted(playable().filter(x=>x.hasVideo&&!isWedding(x)&&realArtist(x)&&!promoRe.test(x.name)&&vokCache[x.id]!==0&&(x._ts||0)>Date.parse('2023-01-01')));"),
 # mini-player like YT Music: like / play / next only (swipe down dismisses)
 (""" <button class="tbtn" data-act="next" id="miniNext" aria-label="Next"></button>
 <button class="tbtn" data-act="closeMini" id="miniClose" aria-label="Close player"></button>""",
  """ <button class="tbtn" data-act="next" id="miniNext" aria-label="Next"></button>"""),
 ("$('#miniNext').innerHTML=ic('next');$('#miniClose').innerHTML=ic('close');",
  "$('#miniNext').innerHTML=ic('next');"),
 # covers v6 (new clean artwork, no text on the picture)
 ("?v=5", "?v=6"),
]
patch("app.html", APP)

BUILD = [
 ('const C="yidmusic-shell-v24"', 'const C="yidmusic-shell-v25"'),
 # generated cover: clean picture, NO title/artist text printed on it
 (""" <text x="48" y="520" font-family="Arial,sans-serif" font-size="54" font-weight="700" fill="#fff">${escX(title.slice(0,26))}</text>
 <text x="48" y="578" font-family="Arial,sans-serif" font-size="36" fill="rgba(255,255,255,.85)">${escX(artist.slice(0,30))}</text>
 <text x="540" y="600" font-family="Arial,sans-serif" font-size="64" font-weight="700" fill="rgba(255,255,255,.35)" text-anchor="middle">${initial}</text>""",
  """ <text x="320" y="590" font-family="Arial,sans-serif" font-size="72" font-weight="700" fill="rgba(255,255,255,.4)" text-anchor="middle">${initial}</text>"""),
 # real singer photo as cover when the song itself has no art
 ("""   if(song&&song.cover&&/^https:\\/\\//.test(song.cover)&&!String(song.cover).includes("emoji")){""",
  """   if(song&&song.artist_img&&/^https:\\/\\//.test(song.artist_img)){
     try{const f=await fetch(song.artist_img);
       if(f.ok){const resp=new Response(f.body,{headers:{"content-type":f.headers.get("content-type")||"image/jpeg","cache-control":"public,max-age=604800,immutable"}});
         if(ctx)ctx.waitUntil(caches.default.put(req,resp.clone()).catch(()=>{}));return resp;}}catch(e){}}
   if(song&&song.cover&&/^https:\\/\\//.test(song.cover)&&!String(song.cover).includes("emoji")){"""),
 # wedding tracks + generic titles are NEVER duplicates (every wedding has
 # its own "01 Chupa" — dedupe was eating whole weddings, added:0)
 ("""   const dupKey=x=>{const a=normD(x.artist),t=normD(x.title);return(a&&a!=="yidmusic"&&t)?t+"|"+a:null};""",
  """   const isWedId=id=>String(id).startsWith("Weddingst"+"odownload/")||new RegExp("^Music"+"OnTime/\\\\d+-\\\\d+$").test(String(id))||/-\\d+$/.test(String(id));
   const dupKey=x=>{if(isWedId(x.id))return null;const a=normD(x.artist),t=normD(x.title);
     if(/^(chupa|meal|first dance|second dance|third dance|kumzitz|pre dance|ballad|classical|upbeat|hora|intro|track|song)\\b/.test(t))return null;
     return(a&&a!=="yidmusic"&&t)?t+"|"+a:null};"""),
 # delete by opaque public id too (dedupe bot sends those; never matched)
 ("""   if(it.delete){const pre=String(it.id).replace(/\\*$/,"");for(let i=cur.length-1;i>=0;i--)if(cur[i].id===it.id||cur[i].id.startsWith(pre))cur.splice(i,1);continue;}""",
  """   if(it.delete){const pre=String(it.id).replace(/\\*$/,"");for(let i=cur.length-1;i>=0;i--)if(cur[i].id===it.id||tok(cur[i].id)===it.id||cur[i].id.startsWith(pre))cur.splice(i,1);continue;}"""),
 # songs: real id for internal scripts (x-secret), duration, cover v6, clean title
 (""".map(x=>({id:tok(x.id),title:cleanTitle(x.title),""",
  """.map(x=>({id:tok(x.id),rid:req.headers.get("x-secret")===env.INGEST_SECRET?x.id:undefined,duration:x.duration||null,title:cleanTitle(x.title)==="YidMusic"?"Song":cleanTitle(x.title),"""),
 ('cover:"/api/cover/"+tok(x.id)+"?v=5",', 'cover:"/api/cover/"+tok(x.id)+"?v=6",'),
 ('cover:"/api/cover/"+tok((list.find(s=>s.cover_file_id)||list[0]).id)+"?v=5",',
  'cover:"/api/cover/"+tok((list.find(s=>s.cover_file_id)||list[0]).id)+"?v=6",'),
 # purge the old disabled test account so it never shows in Admin again
 (""" for(const x of auth.users||[])x.role=roleOf(x);
 for(const x of auth.users||[])x.role=roleOf(x);""",
  """ auth.users=(auth.users||[]).filter(x=>String(x.email||"").toLowerCase()!=="test@yidmusic.test");
 for(const x of auth.users)x.role=roleOf(x);"""),
]
patch("build.py", BUILD)

# Google ID-token sign-in: needs only a Google client ID (no secret).
# Insert endpoint before the OAuth callback handler.
s = open("build.py").read()
anchor = '   if(u.pathname==="/api/auth/google/callback"){'
assert anchor in s and "google-idtoken" not in s
endpoint = '''   if(u.pathname==="/api/auth/google-idtoken"&&req.method==="POST"){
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
'''
s = s.replace(anchor, endpoint + anchor, 1)
# google flag: client ID alone is enough now
s = s.replace("google:!!(env.GOOGLE_CLIENT_ID&&env.GOOGLE_CLIENT_SECRET)",
              "google:!!env.GOOGLE_CLIENT_ID")
open("build.py", "w").write(s)
print("google idtoken endpoint added")
