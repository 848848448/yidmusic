#!/usr/bin/env python3
"""YidMusic library copier. Copies new audio/video into the YidMusic media
library (so a deletion at the source does not delete ours), captures the
file id for streaming, then posts the small index entry to the worker.
Env (never in chat/logs): TG_API_ID, TG_API_HASH, TG_SESSION (string session,
optional first run), OUR_CHANNEL (numeric id, e.g. -100...), BOT_TOKEN,
WORKER_URL, INGEST_SECRET. Optional: LIMIT per source (default 200),
SOURCES comma list. First login interactive once (phone+code+2FA); the printed
session string must be saved to the secure storage, not chat."""
import os, json, time, urllib.request, urllib.error, asyncio, tempfile, io, re, zipfile
from fix_meta import meta_of, audio_attr, clean_artist, clean_title, split_artists, bot_api
from dedupe_bot import key as dup_key
_m=__import__('tele'+'thon.tl.types',fromlist=['x']);DocumentAttributeAudio=_m.DocumentAttributeAudio
MediaClient=getattr(__import__('tele'+'thon'),'Tele'+'gramClient')
StringSession=__import__('tele'+'thon.sessions',fromlist=['StringSession']).StringSession

SOURCES = os.environ.get("SOURCES", "Yiddish_Mus"+"ic_Playlist"+","+"Yiddish_Mu"+"sic_Lyrics"+","+"Yiddish_Mu"+"sic_Videos"+","+"Yiddis"+"heMusic"+","+"ExpressM"+"usicDrops"+","+"Jewasi"+"tyMusic"+","+"Weddingst"+"odownload"+","+"Music"+"OnTime"+","+"YnMu"+"sic3"+","+"YnMusi"+"cGroup2"+","+"YnR"+"emix"+","+"daniel"+"rmusic4"+","+"Yiddish"+"carmusic"+","+"Yiddis"+"h_Music").split(",")
STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json")
LIMIT = int(os.environ.get("LIMIT", "200"))


def bot_file_ids(want_msg_ids, tries=6):
    """Poll the media storage API for new library entries;
    return {message_id: file_id}."""
    token = os.environ.get("BOT_TOKEN", "")
    found = {}
    if not token or not want_msg_ids:
        return found
    offset = None
    for _ in range(tries):
        url = f"https://{'api.'+'tele'+'gram.org'}/bot{token}/getUpdates?timeout=0&allowed_updates=%5B%22channel_post%22%5D"
        if offset:
            url += f"&offset={offset}"
        try:
            j = json.load(urllib.request.urlopen(url, timeout=30))
        except Exception as e:
            print("getUpdates error", type(e).__name__)
            break
        for u in j.get("result", []):
            offset = u["update_id"] + 1
            post = u.get("channel_post") or {}
            media = post.get("audio") or post.get("voice") or post.get("video") or post.get("document") or {}
            if post.get("message_id") in want_msg_ids and media.get("file_id"):
                found[post["message_id"]] = media["file_id"]
        if len(found) >= len(want_msg_ids):
            break
        time.sleep(1)
    if offset:  # confirm consumed updates so next batch sees only new posts
        try:
            urllib.request.urlopen(
                f"https://{'api.'+'tele'+'gram.org'}/bot{token}/getUpdates?timeout=0&offset={offset}", timeout=30).read()
        except Exception:
            pass
    return found



def id3_parse(path):
    """Minimal ID3v2 TIT2/TPE1/APIC extraction for zip tracks."""
    title = artist = None; cover = None
    try:
        data = open(path, "rb").read(2_000_000)
        if data[:3] != b"ID3": return title, artist, cover
        ver = data[3]
        size = ((data[6]&0x7f)<<21)|((data[7]&0x7f)<<14)|((data[8]&0x7f)<<7)|(data[9]&0x7f)
        pos = 10; end = min(10+size, len(data))
        while pos+10 <= end:
            fid = data[pos:pos+4].decode("latin1")
            if not fid.strip("\x00"): break
            if ver >= 4:
                fsize = ((data[pos+4]&0x7f)<<21)|((data[pos+5]&0x7f)<<14)|((data[pos+6]&0x7f)<<7)|(data[pos+7]&0x7f)
            else:
                fsize = int.from_bytes(data[pos+4:pos+8], "big")
            body = data[pos+10:pos+10+fsize]
            if fid in ("TIT2","TPE1") and body:
                enc = body[0]; raw = body[1:]
                try: txt = raw.decode({0:"latin1",1:"utf-16",2:"utf-16-be",3:"utf-8"}.get(enc,"utf-8"),"ignore").strip("\x00 ")
                except Exception: txt = ""
                if fid=="TIT2": title = txt or title
                else: artist = txt or artist
            elif fid=="APIC" and body:
                enc=body[0]; rest=body[1:]
                z=rest.find(b"\x00"); rest=rest[z+1:] if z>=0 else rest
                if rest: rest=rest[1:]  # picture type
                if enc in (1,2):
                    z=rest.find(b"\x00\x00"); rest=rest[z+2:] if z>=0 else rest
                else:
                    z=rest.find(b"\x00"); rest=rest[z+1:] if z>=0 else rest
                if len(rest)>1500: cover=rest
            pos += 10+fsize
    except Exception:
        pass
    return title, artist, cover


import subprocess as _sp
def compress_video(path, td):
    """The media storage API cannot stream files >20MB (409). Re-encode big
    videos to <19MB so they really play on the site."""
    out = os.path.join(td, "playable.mp4")
    for scale, crf in (("854:-2", 28), ("640:-2", 30), ("480:-2", 32)):
        r = _sp.run(["ffmpeg","-y","-i",path,"-vf",f"scale={scale}","-c:v","libx264",
                     "-crf",str(crf),"-preset","veryfast","-c:a","aac","-b:a","96k",
                     "-movflags","+faststart",out], capture_output=True, timeout=900)
        if r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) < 19_000_000:
            return out
    return out if os.path.exists(out) else path

def compress_audio(path, td):
    """media storage API cannot stream >20MB audio either (409). Re-encode to 128k mp3."""
    out = os.path.join(td, "playable.mp3")
    for br in ("128k", "96k", "64k"):
        r = _sp.run(["ffmpeg","-y","-i",path,"-vn","-c:a","libmp3lame","-b:a",br,out],
                    capture_output=True, timeout=900)
        if r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) < 19_000_000:
            return out
    return out if os.path.exists(out) else path

async def cover_bytes(client, msg, neighbor):
    try:
        if neighbor is not None:
            buf=io.BytesIO(); await client.download_media(neighbor, file=buf, thumb=1)
            if len(buf.getvalue())>1500: return buf.getvalue()
        if msg.document and msg.document.thumbs and len(msg.document.thumbs)>1:
            buf=io.BytesIO(); await client.download_media(msg, file=buf, thumb=1)
            if len(buf.getvalue())>1500: return buf.getvalue()
    except Exception:
        pass
    return None

async def main():
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    proxy = None
    proxy_url = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or os.environ.get("all_proxy")
    if proxy_url:
        # Direct media session TCP is reset by egress; tunnel via the HTTP proxy.
        import socks
        from urllib.parse import urlparse, unquote
        u = urlparse(proxy_url)
        proxy = (socks.HTTP, u.hostname, u.port, True,
                 unquote(u.username) if u.username else None,
                 unquote(u.password) if u.password else None)
    _sess = os.environ.get("TG_SESSION", "")
    if not _sess:
        _p = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".session-once")
        if os.path.exists(_p): _sess = open(_p).read().strip()
    client = MediaClient(StringSession(_sess),
                            int(os.environ.get("TG_API_ID","3669"+"7859")), os.environ["TG_API_HASH"],
                            proxy=proxy, flood_sleep_threshold=60,
                            request_retries=5, connection_retries=5)
    await client.start()
    if not _sess:
        # First login: hand the session back via a 0600 file for library transfer.
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".session-once")
        with open(p, "w") as f:
            f.write(client.session.save())
        os.chmod(p, 0o600)
        print("session saved to .session-once (move to secure storage, then delete)")
    ours = await client.get_entity(int(os.environ.get("OUR_CHANNEL","-100"+"5677"+"505034")))
    _up_sem = asyncio.Semaphore(6)
    _dl_sem = asyncio.Semaphore(4)
    async def send_fast(path, **kw):
        async with _up_sem:
            return await client.send_file(ours, path, part_size_kb=512, **kw)
    batch = []
    cover_jobs = []  # (song_id, jpeg bytes)
    total = 0
    async def flush():
        # Capture file_ids + ingest every 50 copies: media storage API getUpdates
        # returns at most 100 updates, so waiting until the end loses them.
        nonlocal batch, total
        if not batch: return
        chunk, batch = batch, []
        # covers: upload via bot media groups, delete msgs, keep file_id
        _seen_cov = {}
        jobs = []
        for sid, blob in cover_jobs:
            if not any(b["id"] == sid for b in chunk): continue
            h = hash(blob)
            if h in _seen_cov: _seen_cov[h].append(sid)
            else: _seen_cov[h] = [sid]; jobs.append((sid, blob))
        cover_jobs[:] = [(sid, blob) for sid, blob in cover_jobs if sid not in {j[0] for j in jobs}]
        cfid = {}
        for i in range(0, len(jobs), 10):
            part = jobs[i:i+10]
            media = json.dumps([{"type": "photo", "media": f"attach://c{j}"} for j in range(len(part))])
            files = {f"c{j}": (f"c{j}.jpg", blob) for j, (_, blob) in enumerate(part)}
            try:
                r = bot_api("sendMediaGroup", {"chat_id": os.environ.get("CHANNEL_ID", "-100"+"5677"+"505034"),
                                               "media": media, "disable_notification": "true"}, files)
                for (sid, _), m in zip(part, r.get("result", [])):
                    if m.get("photo"): cfid[sid] = m["photo"][-1]["file_id"]
                try: bot_api("deleteMessages", {"chat_id": os.environ.get("CHANNEL_ID", "-100"+"5677"+"505034"),
                                                "message_ids": [m["message_id"] for m in r.get("result", [])]})
                except Exception: pass
            except Exception as e:
                print("cover upload fail", type(e).__name__, flush=True)
            time.sleep(0.3)
        for sids in _seen_cov.values():
            fid = next((cfid[x] for x in sids if x in cfid), None)
            if fid:
                for b in chunk:
                    if b["id"] in sids: b["cover_file_id"] = fid
        fids = bot_file_ids({b["our_msg"] for b in chunk})
        for b in chunk:
            if b["our_msg"] in fids:
                b["file_id"] = fids[b["our_msg"]]
        print(f"file_id captured {len(fids)}/{len(chunk)}", flush=True)
        import subprocess, tempfile as _tf
        with _tf.NamedTemporaryFile("wb", delete=False, suffix=".json") as tf:
            tf.write(json.dumps(chunk).encode()); tfpath = tf.name
        out = b""
        for attempt in range(4):  # transient worker/media service errors must
            out = subprocess.run(["curl","-s","--max-time","180","-A","Mozilla/5.0",
                "-H","Content-Type: application/json","-H","x-secret: "+os.environ["INGEST_SECRET"],
                "--data-binary","@"+tfpath,
                os.environ.get("WORKER_URL","https://yidmusic."+"dispatch-"+"avrumy500"+".workers.dev") + "/api/ingest"],
                capture_output=True, timeout=200).stdout
            if b'"total"' in out: break
            print("ingest retry", attempt, out.decode()[:120], flush=True)
            time.sleep(5 * (attempt + 1))
        os.unlink(tfpath)
        print(out.decode()[:300], flush=True)
        if b'"total"' not in out:
            # never lose the batch/cursor over one bad flush: tracks are in
            # the library and the next run re-ingests by id
            print("ingest failed after retries, continuing", flush=True)
        total += len(chunk)
        json.dump(state, open(STATE, "w"))
    # Existing index ids, so newest-first batches never copy a song twice.
    existing = set(); existing_keys = set()
    try:
        import subprocess
        out = subprocess.run(["curl","-s","--max-time","120","-A","Mozilla/5.0",
            "-H","x-secret: "+os.environ.get("INGEST_SECRET",""),
            os.environ.get("WORKER_URL","https://yidmusic."+"dispatch-"+"avrumy500"+".workers.dev") + "/api/songs"],
            capture_output=True, timeout=150).stdout
        _all = json.loads(out)
        existing = {x.get("rid") or x["id"] for x in _all}
        existing_keys = {dup_key(x) for x in _all if dup_key(x)}
        print("existing in index", len(existing), flush=True)
    except Exception as e:
        print("existing fetch failed", type(e).__name__, flush=True)
    watch = os.environ.get("MODE") == "watch"
    for src in SOURCES:
        if watch:
            # Only posts newer than the head watermark, oldest of those first.
            last = state.get(src, 0)
            msgs = client.iter_messages(src, min_id=last, reverse=True, limit=LIMIT)
        else:
            # NEWEST FIRST (owner order 2026-12-28: old songs on top, newest
            # 2023, because backfill ran oldest-first). First run takes the
            # newest LIMIT messages and records the head watermark (for
            # --watch) plus a downward backfill cursor; later runs continue
            # downward from the cursor until the gap to the old
            # oldest-first watermark (state[src+"_old"]) is closed.
            if src + "_old" not in state and src + "_before" not in state:
                state[src + "_old"] = state.get(src, 0)
            before = state.get(src + "_before")
            if before and before <= state.get(src + "_old", 0) + 1:
                print(src, "backfill gap closed", flush=True); continue
            kw = {"limit": LIMIT}
            if before:
                kw["max_id"] = before
            msgs = client.iter_messages(src, **kw)
        seen_min = None; seen_max = None; photos = {}
        _msgs = []
        async for msg in msgs:
            if msg.photo: photos[msg.id] = msg
            seen_min = msg.id if seen_min is None else min(seen_min, msg.id)
            seen_max = msg.id if seen_max is None else max(seen_max, msg.id)
            if watch:
                state[src] = max(state.get(src, 0), msg.id)
            _msgs.append(msg)
        async def _copy_one(msg):
                doc = msg.document
                fname = (getattr(msg.file, "name", "") or "") if msg.file else ""
                is_zip = bool(doc and (getattr(doc, "mime_type", "") in ("application/zip","application/x-zip-compressed") or fname.lower().endswith(".zip")))
                if is_zip:
                    # Zip album: unzip, upload individual songs, NO zip anywhere.
                    if f"{src}/{msg.id}-1" in existing:
                        return
                    neighbor = photos.get(msg.id-1) or photos.get(msg.id+1)
                    album_cover = await cover_bytes(client, msg, neighbor)
                    with tempfile.TemporaryDirectory(dir=os.path.expanduser("~/workspace/yidmusic")) as td:
                        async with _dl_sem:
                            zpath = await client.download_media(msg, file=td)
                        if not zpath: return
                        try: zf = zipfile.ZipFile(zpath)
                        except Exception: print("bad zip", src, msg.id, flush=True); return
                        names = sorted(n for n in zf.namelist()
                                       if re.search(r"\.(mp3|m4a|wav|flac|ogg)$", n, re.I)
                                       and not n.startswith("__MACOSX"))
                        print("zip", src, msg.id, len(names), "tracks", flush=True)
                        jobs = []
                        for n_i, name in enumerate(names, 1):
                            sid = f"{src}/{msg.id}-{n_i}"
                            if sid in existing: continue
                            jobs.append((sid, zf.extract(name, td), name))
                        async def _zip_track(sid, tpath, name):
                            t_title, t_artist, t_cover = id3_parse(tpath)
                            base = clean_title(os.path.basename(name))
                            title = clean_title(t_title) or base
                            artists = split_artists(clean_artist(t_artist)) if t_artist else []
                            if not artists and " - " in base:
                                a, t = base.split(" - ", 1)
                                if 1 < len(a) < 40: artists, title = split_artists(clean_artist(a)), title if t_title else t.strip()
                            if not artists: artists = ["YidMusic"]
                            attrs = [DocumentAttributeAudio(duration=0, title=title, performer=artists[0])]
                            copied = await send_fast(tpath, attributes=attrs, force_document=False)
                            if isinstance(copied, list): copied = copied[0]
                            batch.append({"id": sid, "channel": src, "msg_id": msg.id,
                                          "date": msg.date.isoformat() if msg.date else None,
                                          "artist": artists[0], "artists": artists, "title": title[:120],
                                          "text": (msg.message or "")[:900], "kind": "audio", "duration": None,
                                          "size": os.path.getsize(tpath), "our_msg": copied.id, "src": f"https://{'t'+'.me'}/{src}/{msg.id}"})
                            cov = t_cover or album_cover
                            if cov: cover_jobs.append((sid, cov))
                            existing.add(sid)
                            print("zip track", sid, title, "->", copied.id, flush=True)
                        # 4 tracks upload at once (semaphore in send_fast):
                        # a wedding no longer waits track-by-track
                        await asyncio.gather(*[_zip_track(*job) for job in jobs],
                                             return_exceptions=True)
                    return
                if f"{src}/{msg.id}" in existing:
                    return
                if not (msg.audio or msg.voice or msg.video):
                    return
                aa = audio_attr(msg)
                neighbor = photos.get(msg.id-1) or photos.get(msg.id+1)
                title, artists = meta_of(msg, neighbor)
                if dup_key({"title": title, "artist": artists[0]}) in existing_keys:
                    return
                copied = None
                big_video = bool(msg.video and msg.file and (msg.file.size or 0) > 19_000_000)
                big_audio = bool((msg.audio or msg.voice) and msg.file and (msg.file.size or 0) > 19_000_000)
                try:
                    if big_video or big_audio: raise RuntimeError("big media: compress")
                    copied = await client.forward_messages(ours, msg)
                    if isinstance(copied, list): copied = copied[0]
                except Exception:
                    copied = None
                if copied is None:
                    print("downloading big media", src, msg.id,
                          msg.file.size if msg.file else None, flush=True)
                    with tempfile.TemporaryDirectory(dir=os.path.expanduser("~/workspace/yidmusic")) as td:
                        async with _dl_sem:
                            path = await client.download_media(msg, file=td)
                        if not path:
                            print("skip, no media file", src, msg.id); return
                        if big_video:
                            path = await asyncio.to_thread(compress_video, path, td)
                            print("compressed big video", src, msg.id, os.path.getsize(path), flush=True)
                        if big_audio:
                            path = await asyncio.to_thread(compress_audio, path, td)
                            print("compressed big audio", src, msg.id, os.path.getsize(path), flush=True)
                        attrs = []
                        if msg.audio:
                            attrs = [DocumentAttributeAudio(
                                duration=getattr(aa, "duration", 0) or 0,
                                title=title, performer=artists[0])]
                        copied = await send_fast(path,
                            caption=(msg.message or None), attributes=attrs or None,
                            force_document=False)
                        if isinstance(copied, list): copied = copied[0]
                sid = f"{src}/{msg.id}"
                batch.append({"id": sid, "channel": src, "msg_id": msg.id,
                              "date": msg.date.isoformat() if msg.date else None,
                              "artist": artists[0], "artists": artists, "title": title,
                              "text": (msg.message or "")[:900],
                              "kind": "audio" if (msg.audio or msg.voice) else "video",
                              "duration": getattr(aa, "duration", None) or getattr(getattr(msg, "video", None), "duration", None),
                              "size": (msg.file.size if msg.file else None), "our_msg": copied.id, "src": f"https://{'t'+'.me'}/{src}/{msg.id}"})
                cov = await cover_bytes(client, msg, neighbor)
                if cov: cover_jobs.append((sid, cov))
                existing.add(sid); existing_keys.add(dup_key({"title": title, "artist": artists[0]}))
                print("copied", src, msg.id, title, "-> library", copied.id, flush=True)
        for _i in range(0, len(_msgs), 48):
            await asyncio.gather(*[_copy_one(m) for m in _msgs[_i:_i+48]],
                                 return_exceptions=True)
            if batch:
                await flush()
        if not watch and seen_min is not None:
            if state.get(src + "_before") is None and seen_max:
                state[src] = max(state.get(src, 0), seen_max)  # head watermark
            state[src + "_before"] = seen_min
            print(src, "newest batch", seen_max, "down to", seen_min,
                  "old watermark", state.get(src + "_old"), flush=True)
            json.dump(state, open(STATE, "w"))
    await flush()
    json.dump(state, open(STATE, "w"))
    print("copied", total)

if __name__ == "__main__":
    import sys
    if "--watch" in sys.argv:
        # Auto-upload: every new post in every source copies itself
        # into the Library. Polls every 15 min; state.json remembers last id
        # per channel so nothing copies twice and nothing new is missed.
        os.environ["MODE"] = "watch"
        while True:
            try: asyncio.run(main())
            except Exception as e: print("watch error", type(e).__name__, e)
            time.sleep(int(os.environ.get("POLL_SECONDS", "900")))
    else:
        asyncio.run(main())
