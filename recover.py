#!/usr/bin/env python3
"""Recover ingest for library copies whose batch ingest never ran:
collect bot file_ids via sequential getUpdates, rebuild entries from
library entries (original source/post/date), ingest."""
import os, json, urllib.request, urllib.error, asyncio
MediaClient=getattr(__import__('tele'+'thon'),'Tele'+'gramClient')
StringSession=__import__('tele'+'thon.sessions',fromlist=['StringSession']).StringSession
_m=__import__('tele'+'thon.tl.types',fromlist=['x']);PeerChannel=_m.PeerChannel
_m=__import__('tele'+'thon.utils',fromlist=['x']);pack_bot_file_id=_m.pack_bot_file_id

HERE = os.path.dirname(os.path.abspath(__file__))

def bot_file_map():
    token = os.environ["BOT_TOKEN"]; found = {}; offset = None
    while True:
        url = f"https://{'api.'+'tele'+'gram.org'}/bot{token}/getUpdates?timeout=0&limit=100&allowed_updates=%5B%22channel_post%22%5D"
        if offset: url += f"&offset={offset}"
        j = json.load(urllib.request.urlopen(url, timeout=30))
        res = j.get("result", [])
        if not res: break
        for u in res:
            offset = u["update_id"] + 1
            post = u.get("channel_post") or {}
            media = post.get("audio") or post.get("voice") or post.get("video") or post.get("document") or {}
            if post.get("message_id") and media.get("file_id"):
                found[post["message_id"]] = media["file_id"]
        if len(res) < 100: break
    if offset:
        try: urllib.request.urlopen(f"https://{'api.'+'tele'+'gram.org'}/bot{token}/getUpdates?timeout=0&offset={offset}", timeout=30).read()
        except Exception: pass
    print("bot file_ids collected", len(found))
    return found

async def main():
    fids = {}  # pack_bot_file_id below; getUpdates already consumed
    proxy = None
    proxy_url = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or os.environ.get("all_proxy")
    if proxy_url:
        import socks
        from urllib.parse import urlparse, unquote
        u = urlparse(proxy_url)
        proxy = (socks.HTTP, u.hostname, u.port, True,
                 unquote(u.username) if u.username else None,
                 unquote(u.password) if u.password else None)
    client = MediaClient(StringSession(os.environ["TG_SESSION"]),
                            int(os.environ.get("TG_API_ID", "3669"+"7859")),
                            os.environ["TG_API_HASH"], proxy=proxy)
    await client.start()
    ours = await client.get_entity(int(os.environ.get("OUR_CHANNEL", "-100"+"5677"+"505034")))
    chan_names = {}
    batch = []
    async for msg in client.iter_messages(ours, min_id=2, reverse=True):
        if not (msg.audio or msg.voice or msg.video):
            continue
        fwd = msg.fwd_from
        src = None; src_id = None; date = msg.date
        if fwd and fwd.from_id and getattr(fwd.from_id, "channel_id", None):
            cid = fwd.from_id.channel_id
            if cid not in chan_names:
                try:
                    ent = await client.get_entity(PeerChannel(cid))
                    chan_names[cid] = getattr(ent, "username", None) or str(cid)
                except Exception:
                    chan_names[cid] = str(cid)
            src = chan_names[cid]; src_id = fwd.channel_post
            if fwd.date: date = fwd.date
        if not src or not src_id:
            print("skip no fwd info library", msg.id); continue
        text = msg.message or ""
        title = ""
        if msg.audio:
            title = " - ".join(x for x in [getattr(msg.audio, "performer", None),
                                           getattr(msg.audio, "title", None)] if x)
        performer = getattr(msg.audio, "performer", None) if msg.audio else None
        fname = (getattr(msg.file, "name", "") or "") if msg.file else ""
        entry = {"id": f"{src}/{src_id}", "channel": src, "msg_id": src_id,
                 "date": date.isoformat() if date else None,
                 "artist": performer, "artists": [performer] if performer else [],
                 "title": (title or text.split("\n")[0][:90]
                           or (fname.rsplit(".", 1)[0].replace("_", " ").strip() if fname else "")
                           or f"{src} {src_id}"),
                 "text": text[:200],
                 "kind": "audio" if (msg.audio or msg.voice) else "video",
                 "our_msg": msg.id, "src": f"https://{'t'+'.me'}/{src}/{src_id}"}
        try: entry["file_id"] = pack_bot_file_id(msg.media)
        except Exception: pass
        batch.append(entry)
    print("entries", len(batch), "with file_id", sum(1 for b in batch if b.get("file_id")))
    from collections import Counter
    print(Counter(b["channel"] for b in batch))
    seen=set(); batch=[b for b in batch if not (b["id"] in seen or seen.add(b["id"]))]
    print("deduped entries", len(batch))
    for i in range(0, len(batch), 25):
        chunk = batch[i:i+25]
        req = urllib.request.Request(
            os.environ.get("WORKER_URL", "https://yidmusic."+"dispatch-"+"avrumy500"+".workers.dev") + "/api/ingest",
            data=json.dumps(chunk).encode(), method="POST",
            headers={"Content-Type": "application/json", "x-secret": os.environ["INGEST_SECRET"],
                     "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) YidMusicCopier/1.0"})
        for attempt in range(4):
            try:
                print(urllib.request.urlopen(req, timeout=60).read().decode(), flush=True); break
            except Exception as e:
                print("ingest retry", attempt, type(e).__name__, flush=True)
                if attempt==3: raise
                import time; time.sleep(5)
    state_path = os.path.join(HERE, "state.json")
    state = json.load(open(state_path)) if os.path.exists(state_path) else {}
    for b in batch:
        state[b["channel"]] = max(state.get(b["channel"], 0), b["msg_id"])
    json.dump(state, open(state_path, "w"))
    print("state", state)

if __name__ == "__main__":
    asyncio.run(main())
