#!/usr/bin/env python3
"""Make existing >20MB vault videos playable: download, compress <19MB,
re-upload to vault, ingest new file_id for same song id. Runs inside the
copier loop (same session, sequential — never parallel with forwarder)."""
import os, json, asyncio, tempfile, subprocess, urllib.request
from telethon import TelegramClient
from telethon.sessions import StringSession
from forwarder import bot_file_ids, compress_video, compress_audio

BASE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(BASE, "fixed_videos.json")
LIMIT = int(os.environ.get("FIX_LIMIT", "3"))

async def main():
    fixed = set(json.load(open(STATE))) if os.path.exists(STATE) else set()
    proxy = None
    pu = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
    if pu:
        import socks
        from urllib.parse import urlparse, unquote
        u = urlparse(pu)
        proxy = (socks.HTTP, u.hostname, u.port, True, unquote(u.username or ""), unquote(u.password or ""))
    sess = open(os.path.join(BASE, ".session-once")).read().strip()
    client = TelegramClient(StringSession(sess), int(os.environ.get("TG_API_ID", "36697859")),
                            os.environ["TG_API_HASH"], proxy=proxy)
    await client.start()
    ours = await client.get_entity(int(os.environ.get("OUR_CHANNEL", "-1005677505034")))
    done = 0
    async for msg in client.iter_messages(ours, limit=4000):
        if done >= LIMIT:
            break
        if not (msg.video or msg.audio) or not msg.file or (msg.file.size or 0) <= 19_000_000:
            continue
        if msg.id in fixed:
            continue
        fwd = msg.fwd_from
        sid = None
        if fwd and fwd.from_id and getattr(fwd, "channel_post", None):
            try:
                ent = await client.get_entity(fwd.from_id)
                uname = getattr(ent, "username", None)
                if uname:
                    sid = f"{uname}/{fwd.channel_post}"
            except Exception:
                pass
        if not sid:
            fixed.add(msg.id); continue
        print("fixing big media", sid, msg.file.size, flush=True)
        with tempfile.TemporaryDirectory(dir=BASE) as td:
            path = await client.download_media(msg, file=td)
            if not path:
                fixed.add(msg.id); continue
            small = compress_video(path, td) if msg.video else compress_audio(path, td)
            print("compressed to", os.path.getsize(small), flush=True)
            copied = await client.send_file(ours, small, force_document=False)
            if isinstance(copied, list):
                copied = copied[0]
        fids = bot_file_ids({copied.id})
        if copied.id not in fids:
            print("no file_id captured", sid, flush=True); continue
        item = [{"id": sid, "kind": "video" if msg.video else "audio", "file_id": fids[copied.id], "our_msg": copied.id}]
        req = urllib.request.Request(
            os.environ.get("WORKER_URL", "https://yidmusic.dispatch-avrumy500.workers.dev") + "/api/ingest",
            data=json.dumps(item).encode(), method="POST",
            headers={"Content-Type": "application/json", "x-secret": os.environ["INGEST_SECRET"],
                     "User-Agent": "Mozilla/5.0"})
        print(urllib.request.urlopen(req, timeout=60).read()[:200], flush=True)
        fixed.add(msg.id); fixed.add(copied.id); done += 1
        json.dump(sorted(fixed), open(STATE, "w"))
    json.dump(sorted(fixed), open(STATE, "w"))
    print("fixed", done, flush=True)
    await client.disconnect()

if __name__ == "__main__":
    asyncio.run(main())
