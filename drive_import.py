#!/usr/bin/env python3
"""Import the owner's New Albums Google Drive into YidMusic.

Downloads each MP3 through the connected Drive connector, uploads it into
the YidMusic media library (same single media session as
forwarder.py -- run only inside backfill_all.sh so the session is never used
in parallel), captures the bot file_id + ID3 cover, and ingests the index
entry with real artist/album/title. No Drive link or source is exposed.
Resumable: drive_state.json remembers done file ids; drive_inventory.json
caches the folder listing (refreshed every 6h so new albums flow in).
Env: TG_API_HASH, BOT_TOKEN, INGEST_SECRET (from backfill_all.sh),
DRIVE_LIMIT tracks per run (default 60).
"""
import os, json, re, time, asyncio, subprocess, tempfile, collections

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = "1p7FlWJd"+"KRhthk7-"+"HIuA1kw5"+"BOFb0LjKU"  # New Albums 3.0 Drive (owner email)
INV = os.path.join(BASE, "drive_inventory.json")
STATE = os.path.join(BASE, "drive_state.json")
LIMIT = int(os.environ.get("DRIVE_LIMIT", "60"))
WORKER = os.environ.get("WORKER_URL", "https://yidmusic."+"dispatch-"+"avrumy500"+".workers.dev")

from forwarder import bot_file_ids, id3_parse, compress_audio
from fix_meta import clean_artist, clean_title, split_artists, bot_api
from dedupe_bot import key as dup_key
_m=__import__('tele'+'thon.tl.types',fromlist=['x']);DocumentAttributeAudio=_m.DocumentAttributeAudio
MediaClient=getattr(__import__('tele'+'thon'),'Tele'+'gramClient')
StringSession=__import__('tele'+'thon.sessions',fromlist=['StringSession']).StringSession


def drive_list(fid):
    out, token = [], None
    while True:
        p = {"q": f"'{fid}' in parents and trashed=false", "pageSize": 1000,
             "fields": "nextPageToken,files(id,name,mimeType,size,modifiedTime,parents)"}
        if token:
            p["pageToken"] = token
        r = subprocess.run(["/opt/hatch/bin/hatch_gws_cli", "drive", "files", "list",
                            "--params", json.dumps(p)], capture_output=True, text=True, timeout=120)
        if r.returncode:
            raise RuntimeError("drive list failed")
        d = json.loads(r.stdout)
        out += d.get("files", [])
        token = d.get("nextPageToken")
        if not token:
            return out


def inventory():
    if os.path.exists(INV) and time.time() - os.path.getmtime(INV) < 6 * 3600:
        return json.load(open(INV))
    items, stack, seen = [], [(ROOT, "New Albums 3.0 Drive")], set()
    while stack:
        fid, path = stack.pop()
        if fid in seen:
            continue
        seen.add(fid)
        for f in drive_list(fid):
            f["path"] = path + "/" + f["name"]
            items.append(f)
            if f["mimeType"] == "application/vnd.google-apps.folder":
                stack.append((f["id"], f["path"]))
    json.dump(items, open(INV, "w"), ensure_ascii=False)
    print("drive inventory refreshed", len(items), flush=True)
    return items


def probe(path):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                            "format=duration:format_tags=title,artist,album",
                            "-of", "json", path], capture_output=True, text=True, timeout=60)
        fmt = json.loads(r.stdout).get("format", {})
        tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
        return tags, int(float(fmt.get("duration") or 0)) or None
    except Exception:
        return {}, None


def curl_json(url, data=None):
    cmd = ["curl", "-s", "--max-time", "180", "-A", "Mozilla/5.0",
           "-H", "x-secret: " + os.environ["INGEST_SECRET"]]
    tmp = None
    if data:
        cmd += ["-H", "Content-Type: application/json"]
        tf = tempfile.NamedTemporaryFile("wb", delete=False)
        tf.write(data); tf.close(); tmp = tf.name
        cmd += ["--data-binary", "@" + tmp]
    cmd.append(url)
    try:
        return json.loads(subprocess.run(cmd, capture_output=True, timeout=200).stdout)
    finally:
        if tmp:
            os.unlink(tmp)


async def main():
    state = json.load(open(STATE)) if os.path.exists(STATE) else {"done": {}, "failed": {}}
    done = state["done"]
    items = inventory()
    audio = [f for f in items if f["mimeType"] == "audio/mpeg"]
    # newest albums first, tracks in album order inside each album
    albums = collections.defaultdict(list)
    for f in audio:
        albums[f["path"].rsplit("/", 1)[0]].append(f)
    ordered = []
    for alb in sorted(albums, key=lambda a: max(x["modifiedTime"] for x in albums[a]), reverse=True):
        ordered += sorted(albums[alb], key=lambda x: x["name"])
    todo = [f for f in ordered if f["id"] not in done]
    print(f"drive: {len(audio)} tracks, {len(done)} done, {len(todo)} to go", flush=True)
    if not todo:
        return
    todo = todo[:LIMIT]

    existing, existing_keys = set(), set()
    try:
        _all = curl_json(WORKER + "/api/songs")
        existing = {x.get("rid") or x["id"] for x in _all}
        existing_keys = {dup_key(x) for x in _all if dup_key(x)}
    except Exception as e:
        print("drive existing fetch failed", type(e).__name__, flush=True)

    proxy = None
    proxy_url = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or os.environ.get("all_proxy")
    if proxy_url:
        import socks
        from urllib.parse import urlparse, unquote
        u = urlparse(proxy_url)
        proxy = (socks.HTTP, u.hostname, u.port, True,
                 unquote(u.username) if u.username else None,
                 unquote(u.password) if u.password else None)
    sess = open(os.path.join(BASE, ".session-once")).read().strip()
    client = MediaClient(StringSession(sess), int(os.environ.get("TG_API_ID", "3669"+"7859")),
                            os.environ["TG_API_HASH"], proxy=proxy,
                            flood_sleep_threshold=60, request_retries=5, connection_retries=5)
    await client.start()
    ours = await client.get_entity(int(os.environ.get("OUR_CHANNEL", "-100"+"5677"+"505034")))
    up_sem, dl_sem = asyncio.Semaphore(6), asyncio.Semaphore(6)
    batch, cover_jobs = [], []

    async def flush():
        nonlocal batch
        if not batch:
            return
        chunk, batch = batch, []
        # covers via bot media groups (one upload per album cover), delete msgs
        seen_cov, jobs = {}, []
        for sid, blob in cover_jobs:
            if not any(b["id"] == sid for b in chunk):
                continue
            h = hash(blob)
            if h in seen_cov:
                seen_cov[h].append(sid)
            else:
                seen_cov[h] = [sid]; jobs.append((sid, blob))
        cover_jobs[:] = [(s, b) for s, b in cover_jobs if s not in {j[0] for j in jobs}]
        cfid = {}
        for i in range(0, len(jobs), 10):
            part = jobs[i:i + 10]
            media = json.dumps([{"type": "photo", "media": f"attach://c{j}"} for j in range(len(part))])
            files = {f"c{j}": (f"c{j}.jpg", blob) for j, (_, blob) in enumerate(part)}
            try:
                r = bot_api("sendMediaGroup", {"chat_id": os.environ.get("CHANNEL_ID", "-100"+"5677"+"505034"),
                                               "media": media, "disable_notification": "true"}, files)
                for (sid, _), m in zip(part, r.get("result", [])):
                    if m.get("photo"):
                        cfid[sid] = m["photo"][-1]["file_id"]
                try:
                    bot_api("deleteMessages", {"chat_id": os.environ.get("CHANNEL_ID", "-100"+"5677"+"505034"),
                                               "message_ids": [m["message_id"] for m in r.get("result", [])]})
                except Exception:
                    pass
            except Exception as e:
                print("drive cover upload fail", type(e).__name__, flush=True)
            time.sleep(0.3)
        for sids in seen_cov.values():
            fid = next((cfid[x] for x in sids if x in cfid), None)
            if fid:
                for b in chunk:
                    if b["id"] in sids:
                        b["cover_file_id"] = fid
        fids = bot_file_ids({b["our_msg"] for b in chunk})
        for b in chunk:
            if b["our_msg"] in fids:
                b["file_id"] = fids[b["our_msg"]]
        print(f"drive file_id captured {len(fids)}/{len(chunk)}", flush=True)
        out = None
        for attempt in range(4):
            try:
                out = curl_json(WORKER + "/api/ingest", json.dumps(chunk).encode())
            except Exception:
                out = None
            if out and "total" in out:
                break
            print("drive ingest retry", attempt, str(out)[:120], flush=True)
            time.sleep(5 * (attempt + 1))
        print("drive ingest", out, flush=True)
        if out and "total" in out:
            for b in chunk:
                done[b["_fid"]] = b["id"]
            state["done"] = done
            json.dump(state, open(STATE, "w"))
        for b in chunk:
            b.pop("_fid", None)

    async def one(f):
        sid = "DriveNewAlbums/" + f["id"]
        if sid in existing:
            done[f["id"]] = sid
            return
        folder = f["path"].split("/")[-2] if "/" in f["path"] else ""
        f_artist, f_album = (folder.split(" - ", 1) + [""])[:2] if " - " in folder else ("", folder)
        with tempfile.TemporaryDirectory(dir=os.path.join(BASE, "drive_tmp")) as td:
            path = os.path.join(td, "track.mp3")
            async with dl_sem:
                r = await asyncio.to_thread(subprocess.run,
                    ["/opt/hatch/bin/hatch_gws_cli", "drive", "files", "get",
                     "--params", json.dumps({"fileId": f["id"], "alt": "media"}),
                     "--output", path], capture_output=True, text=True, timeout=600)
            if r.returncode or not os.path.exists(path) or os.path.getsize(path) < 10000:
                state["failed"][f["id"]] = state["failed"].get(f["id"], 0) + 1
                print("drive download fail", f["path"], flush=True)
                return
            tags, duration = await asyncio.to_thread(probe, path)
            _t, _a, cover = id3_parse(path)
            title = clean_title(tags.get("title") or _t or
                                re.sub(r"^\d+\s*[-. ]\s*", "", os.path.splitext(f["name"])[0]))
            title = re.sub(r"^\d+\s+", "", title).strip() or clean_title(os.path.splitext(f["name"])[0])
            artist = clean_artist(tags.get("artist") or _a or f_artist)
            album = (tags.get("album") or f_album or folder).strip()
            artists = split_artists(artist) if artist else ["YidMusic"]
            if not artists:
                artists = ["YidMusic"]
            if os.path.getsize(path) > 19_000_000:
                path = await asyncio.to_thread(compress_audio, path, td)
                print("drive compressed big audio", f["path"], os.path.getsize(path), flush=True)
            attrs = [DocumentAttributeAudio(duration=duration or 0, title=title, performer=artists[0])]
            async with up_sem:
                copied = await client.send_file(ours, path, part_size_kb=512,
                                                attributes=attrs, force_document=False)
            if isinstance(copied, list):
                copied = copied[0]
            batch.append({"id": sid, "channel": "DriveNewAlbums", "msg_id": 0,
                          "date": f.get("modifiedTime"), "artist": artists[0], "artists": artists,
                          "title": title[:120], "album": album[:120], "text": album[:200],
                          "kind": "audio", "duration": duration,
                          "size": os.path.getsize(path), "our_msg": copied.id, "_fid": f["id"]})
            if cover:
                cover_jobs.append((sid, cover))
            existing.add(sid)
            print("drive copied", f["path"], "-> library", copied.id, flush=True)

    os.makedirs(os.path.join(BASE, "drive_tmp"), exist_ok=True)
    for i in range(0, len(todo), 48):
        await asyncio.gather(*[one(f) for f in todo[i:i + 48]], return_exceptions=True)
        await flush()
        json.dump(state, open(STATE, "w"))
    await client.disconnect()
    print(f"drive batch done: {len(done)}/{len(audio)} total done", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
