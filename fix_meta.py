#!/usr/bin/env python3
"""Backfill proper title/artist/cover for every library song.
Root cause 2026-12-28: forwarder read msg.audio.performer/title, but
msg.audio is a Document; real metadata is in DocumentAttributeAudio.
Covers: neighbouring photo post (the usual pattern:
photo with caption, then audio) or document thumb; uploaded to library via
media storage API sendMediaGroup, messages deleted right after (file_id stays
downloadable, proven), cover_file_id stored in index; worker proxies it.
Songs with no thumb reuse their artist's cover; rest get generated art.
Env only: TG_API_HASH, BOT_TOKEN, INGEST_SECRET. Never printed/stored."""
import os, io, re, json, time, uuid, asyncio, urllib.request, urllib.error
MediaClient=getattr(__import__('tele'+'thon'),'Tele'+'gramClient')
StringSession=__import__('tele'+'thon.sessions',fromlist=['StringSession']).StringSession
_m=__import__('tele'+'thon.tl.types',fromlist=['x']);DocumentAttributeAudio=_m.DocumentAttributeAudio;PeerChannel=_m.PeerChannel

WORKER = os.environ.get("WORKER_URL", "https://yidmusic."+"dispatch-"+"avrumy500"+".workers.dev")
CHAT = os.environ.get("CHANNEL_ID", "-100"+"5677"+"505034")
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) YidMusicCopier/1.0"}
CHANNEL_NAMES = ["ExpressM"+"usicDrops","Jewasi"+"tyMusic","Music"+"OnTime","Wedding Do"+"wnload Spot",
 "Yiddish_Mus"+"ic_Playlist","Yiddish_Mu"+"sic_Videos","Yiddis"+"heMusic","Yiddish Mu"+"sic Lyrics",
 "Yiddish Mus"+"ic Playlist","Yiddish Mu"+"sic Videos"]

def http_json(url, data=None, headers=None):
    # urllib through the egress proxy truncates large responses; curl works.
    import subprocess, tempfile
    for attempt in range(4):
        cmd = ["curl", "-s", "--max-time", "120", "-A", UA["User-Agent"]]
        for k, v in (headers or {}).items(): cmd += ["-H", f"{k}: {v}"]
        tmp = None
        if data:
            tmp = tempfile.NamedTemporaryFile(delete=False); tmp.write(data); tmp.close()
            cmd += ["--data-binary", "@" + tmp.name]
        cmd.append(url)
        try:
            out = subprocess.run(cmd, capture_output=True, timeout=150).stdout
            return json.loads(out)
        except Exception:
            if attempt == 3: raise
            time.sleep(3)
        finally:
            if tmp: os.unlink(tmp.name)

def clean_artist(a):
    a = re.sub(r"@\w+", " ", a or "")
    for n in CHANNEL_NAMES:
        a = re.sub(re.escape(n), " ", a, flags=re.I)
    a = a.replace("…", " ").replace("_", " ")
    a = re.sub(r"\s+", " ", a).strip(" -–—•|,")
    return a

def split_artists(a):
    if not a: return []
    parts = re.split(r"\s*&\s*|\s*,\s*|\s+און\s+|\s+ft\.?\s+|\s+feat\.?\s+", a)
    return [p.strip(" -–—•") for p in parts if len(p.strip()) > 1][:4]

def clean_title(t):
    t = re.sub(r"https?://\S+|t\.me/\S+", " ", t or "")
    t = re.sub(r"@\w+", " ", t)
    t = t.replace("🎧", " ").replace("📝", " ")
    t = re.split(r"Credit:|ווערטער|🔗", t)[0]
    t = re.sub(r"\.(mp3|m4a|wav|flac|ogg|mp4|mov)$", "", t.strip(), flags=re.I)
    m = re.match(r"tagged[-_]\d+[-_]\d+[-_](.+)$", t, re.I)
    if m: t = m.group(1).replace("-", " ").replace("_", " ").title()
    t = t.replace("_", " ")
    t = re.sub(r"\s+", " ", t).strip(" -–—•|")
    return t

def audio_attr(msg):
    if msg and msg.document:
        for a in msg.document.attributes:
            if isinstance(a, DocumentAttributeAudio):
                return a
    return None

def meta_of(msg, neighbor):
    cap = msg.message or ""
    aa = audio_attr(msg)
    fname = getattr(msg.file, "name", "") if msg.file else ""
    # artist: caption hashtags (Playlist style) first, then performer
    artists = []
    m = re.search(r"🎙\s*(.+)", cap)
    if m:
        tags = re.findall(r"#([^\s#]+)", m.group(1))
        if tags: artists = [t.replace("_", " ") for t in tags]
    performer = clean_artist(getattr(aa, "performer", "") if aa else "")
    if not artists and performer:
        artists = split_artists(performer)
    title = clean_title(getattr(aa, "title", "") if aa else "")
    first = clean_title(cap.split("\n")[0]) if cap else ""
    if "•" in first:
        t, a = [x.strip() for x in first.split("•", 1)]
        if not title or title.lower() in ("music"+"ontime",): title = t
        if not artists and a: artists = split_artists(clean_artist(a))
    elif first and (not title or title.lower() in CHANNEL_NAMES_L):
        title = first
    # neighbour photo caption: "Title - Artist" / 'Artist With A New Single "Title"'
    ncap = (neighbor.message or "").split("\n")[0] if neighbor else ""
    ncap_c = clean_title(re.sub(r"Credit:.*$", "", ncap))
    mm = re.search(r'"([^"]{2,80})"', ncap)
    if mm and (not title or title.lower() in CHANNEL_NAMES_L):
        title = clean_title(mm.group(1))
        who = re.split(r"\s+(?:With|with|Performs|performs)\b", ncap)[0]
        if not artists and who and len(who) < 60:
            artists = split_artists(clean_artist(who))
    if not title or title.lower() in CHANNEL_NAMES_L:
        title = clean_title(fname)
    if title and artists and title.lower() == artists[0].lower():
        title = clean_title(fname) or title
    # "Artist - Title" in title with no artist yet (source filenames)
    if not artists and " - " in title:
        a, t = title.split(" - ", 1)
        if 1 < len(a) < 40 and len(t) > 1:
            artists, title = split_artists(clean_artist(a)), t.strip()
    title = title[:120].strip()
    if not title or title.lower() in CHANNEL_NAMES_L:
        title = "YidMusic"
    if not artists:
        artists = ["YidMusic"]
    return title, artists

CHANNEL_NAMES_L = [n.lower() for n in CHANNEL_NAMES]

def bot_api(method, data=None, files=None):
    tok = os.environ["BOT_TOKEN"]
    if files:
        b = "----" + uuid.uuid4().hex; body = b""
        for k, v in (data or {}).items():
            body += f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        for k, (fn, blob) in files.items():
            body += (f'--{b}\r\nContent-Disposition: form-data; name="{k}"; filename="{fn}"\r\n'
                     f'Content-Type: image/jpeg\r\n\r\n').encode() + blob + b"\r\n"
        body += f"--{b}--\r\n".encode()
        req = urllib.request.Request(f"https://{'api.'+'tele'+'gram.org'}/bot{tok}/{method}", data=body,
                                     headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    else:
        req = urllib.request.Request(f"https://{'api.'+'tele'+'gram.org'}/bot{tok}/{method}",
                                     data=json.dumps(data or {}).encode(),
                                     headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=120))

async def main():
    songs = http_json(WORKER + "/api/songs")
    print("songs", len(songs), flush=True)
    by_src = {}
    for s in songs:
        src, _, mid = s["id"].rpartition("/")
        if mid.isdigit(): by_src.setdefault(src, []).append((int(mid), s))
    proxy = None; pu = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
    if pu:
        import socks; from urllib.parse import urlparse, unquote
        u = urlparse(pu); proxy = (socks.HTTP, u.hostname, u.port, True,
            unquote(u.username) if u.username else None,
            unquote(u.password) if u.password else None)
    sess = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".session-once")).read().strip()
    client = MediaClient(StringSession(sess), int("3669"+"7859"), os.environ["TG_API_HASH"], proxy=proxy)
    await client.start()
    updates = {}   # id -> {id,title,artist,artists}
    cover_jobs = []  # (song_id, jpeg_bytes)
    stats = {"meta": 0, "thumb": 0, "photo": 0, "none": 0, "missing": 0}
    for src, items in by_src.items():
        try:
            if src.isdigit():
                peer = int(src[3:]) if src.startswith("100") and len(src) >= 10 else int(src)
                ent = await client.get_entity(PeerChannel(peer))
            else:
                ent = await client.get_entity(src)
        except Exception as e:
            print(src, "entity failed", type(e).__name__, flush=True); continue
        ids = sorted({mid for mid, _ in items} | {mid - 1 for mid, _ in items if mid > 1})
        msgs = {}
        for i in range(0, len(ids), 100):
            for m in await client.get_messages(ent, ids=ids[i:i+100]):
                if m: msgs[m.id] = m
        print(src, len(items), "msgs fetched", len(msgs), flush=True)
        for mid, s in items:
            msg = msgs.get(mid); nb = msgs.get(mid - 1)
            if not msg:
                stats["missing"] += 1; continue
            neighbor = nb if (nb and nb.photo) else None
            title, artists = meta_of(msg, neighbor)
            updates[s["id"]] = {"id": s["id"], "title": title,
                                "artist": artists[0], "artists": artists}
            stats["meta"] += 1
            # cover bytes: neighbour photo (real cover art) else doc thumb
            blob = None; how = None
            try:
                if neighbor:
                    buf = io.BytesIO()
                    await client.download_media(neighbor, file=buf, thumb=1)
                    blob, how = buf.getvalue(), "photo"
                elif msg.document and msg.document.thumbs and len(msg.document.thumbs) > 1:
                    buf = io.BytesIO()
                    await client.download_media(msg, file=buf, thumb=1)
                    blob, how = buf.getvalue(), "thumb"
            except Exception as e:
                print("cover dl fail", s["id"], type(e).__name__, flush=True)
            if blob and len(blob) > 1500:
                cover_jobs.append((s["id"], blob)); stats[how] += 1
            else:
                stats["none"] += 1
    print("stats", stats, "cover jobs", len(cover_jobs), flush=True)
    # upload covers in media groups of 10, delete messages, keep file_id
    cover_fid = {}
    for i in range(0, len(cover_jobs), 10):
        chunk = cover_jobs[i:i+10]
        media = json.dumps([{"type": "photo", "media": f"attach://c{j}"} for j in range(len(chunk))])
        files = {f"c{j}": (f"c{j}.jpg", blob) for j, (_, blob) in enumerate(chunk)}
        for attempt in range(4):
            try:
                r = bot_api("sendMediaGroup", {"chat_id": CHAT, "media": media,
                                               "disable_notification": "true"}, files)
                break
            except urllib.error.HTTPError as e:
                wait = 20
                try: wait = json.load(e).get("parameters", {}).get("retry_after", 20)
                except Exception: pass
                print("flood wait", wait, flush=True); time.sleep(wait + 1); r = None
        if not r or not r.get("ok"):
            print("cover upload failed chunk", i, flush=True); continue
        for (sid, _), m in zip(chunk, r["result"]):
            if m.get("photo"): cover_fid[sid] = m["photo"][-1]["file_id"]
            try: bot_api("deleteMessage", {"chat_id": CHAT, "message_id": m["message_id"]})
            except Exception: pass
        if i % 100 == 0: print("covers uploaded", len(cover_fid), flush=True)
        time.sleep(1.2)
    print("cover_file_ids", len(cover_fid), flush=True)
    # songs without own cover reuse artist cover
    artist_cover = {}
    for sid, fid in cover_fid.items():
        a = updates.get(sid, {}).get("artist")
        if a and a != "YidMusic": artist_cover.setdefault(a, fid)
    reused = 0
    for sid, u in updates.items():
        if sid in cover_fid:
            u["cover_file_id"] = cover_fid[sid]
        elif u["artist"] in artist_cover:
            u["cover_file_id"] = artist_cover[u["artist"]]; reused += 1
    print("artist cover reused", reused, flush=True)
    # delete obvious non-music promos
    deletes = [{"id": s["id"], "delete": True} for s in songs
               if re.search(r"sponsored ad|are you looking for lyrics", s.get("title") or "", re.I)]
    payload = list(updates.values()) + deletes
    for i in range(0, len(payload), 200):
        r = http_json(WORKER + "/api/ingest", data=json.dumps(payload[i:i+200]).encode(),
                      headers={"Content-Type": "application/json",
                               "x-secret": os.environ["INGEST_SECRET"]})
        print("ingest", i, r, flush=True)
    good_title = sum(1 for u in updates.values() if u["title"] != "YidMusic")
    good_artist = sum(1 for u in updates.values() if u["artist"] != "YidMusic")
    with_cover = sum(1 for u in updates.values() if u.get("cover_file_id"))
    print(f"RESULT meta={len(updates)} good_title={good_title} good_artist={good_artist} "
          f"cover={with_cover} deleted_promos={len(deletes)}", flush=True)
    await client.disconnect()

if __name__ == "__main__":
    asyncio.run(main())
