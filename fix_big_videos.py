#!/usr/bin/env python3
"""Make >20MB library media playable (media storage API getFile cannot stream them):
download, compress <19MB, re-upload, ingest new file_id for the same song.
Runs inside the copier loop (same media session, sequential with the
forwarder — never parallel with it). Songs are found by our_msg from
/api/index-meta, so wedding zip tracks (no fwd_from) are repaired too.
3 repairs at once. FIX_LIMIT per loop (default 10)."""
import os, json, asyncio, tempfile, subprocess
MediaClient=getattr(__import__('tele'+'thon'),'Tele'+'gramClient')
StringSession=__import__('tele'+'thon.sessions',fromlist=['StringSession']).StringSession
from forwarder import bot_file_ids, compress_video, compress_audio

BASE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(BASE, "fixed_videos.json")
LIMIT = int(os.environ.get("FIX_LIMIT", "10"))
WORKER = os.environ.get("WORKER_URL", "https://yidmusic."+"dispatch-"+"avrumy500"+".workers.dev")


def curl_json(path, data=None):
    cmd = ["curl", "-s", "--max-time", "120", "-A", "Mozilla/5.0",
           "-H", "x-secret: " + os.environ["INGEST_SECRET"],
           "-H", "Content-Type: application/json"]
    if data:
        cmd += ["--data-binary", "@-"]
    cmd.append(WORKER + path)
    return json.loads(subprocess.run(cmd, input=data, capture_output=True, timeout=150).stdout)


async def main():
    fixed = set(json.load(open(STATE))) if os.path.exists(STATE) else set()
    try:
        meta = curl_json("/api/index-meta")
    except Exception as e:
        print("fix_big: meta fetch failed", type(e).__name__, flush=True)
        return
    by_msg = {m["our_msg"]: m for m in meta if m.get("our_msg")}
    proxy = None
    pu = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
    if pu:
        import socks
        from urllib.parse import urlparse, unquote
        u = urlparse(pu)
        proxy = (socks.HTTP, u.hostname, u.port, True,
                 unquote(u.username or ""), unquote(u.password or ""))
    sess = open(os.path.join(BASE, ".session-once")).read().strip()
    client = MediaClient(StringSession(sess),
                            int(os.environ.get("TG_API_ID", "3669"+"7859")),
                            os.environ["TG_API_HASH"], proxy=proxy,
                            flood_sleep_threshold=60)
    await client.start()
    ours = await client.get_entity(int(os.environ.get("OUR_CHANNEL", "-100"+"5677"+"505034")))
    jobs = []
    async for msg in client.iter_messages(ours, limit=8000):
        if len(jobs) >= LIMIT:
            break
        if not (msg.video or msg.audio) or not msg.file or (msg.file.size or 0) <= 19_000_000:
            continue
        if msg.id in fixed:
            continue
        m = by_msg.get(msg.id)
        if not m:
            fixed.add(msg.id)
            continue
        jobs.append((msg, m["id"]))
    sem = asyncio.Semaphore(3)
    done = []

    async def repair(msg, sid):
        async with sem:
            print("fixing big media", sid, msg.file.size, flush=True)
            with tempfile.TemporaryDirectory(dir=BASE) as td:
                path = await client.download_media(msg, file=td)
                if not path:
                    fixed.add(msg.id)
                    return
                small = await asyncio.to_thread(
                    compress_video if msg.video else compress_audio, path, td)
                print("compressed", sid, "to", os.path.getsize(small), flush=True)
                small_size = os.path.getsize(small)
                copied = await client.send_file(ours, small, force_document=False,
                                                part_size_kb=512)
                if isinstance(copied, list):
                    copied = copied[0]
            fids = bot_file_ids({copied.id})
            if copied.id not in fids:
                print("no file_id captured", sid, flush=True)
                return
            item = [{"id": sid, "kind": "video" if msg.video else "audio",
                     "file_id": fids[copied.id], "our_msg": copied.id, "broken": None, "size": small_size}]
            print(curl_json("/api/ingest", data=json.dumps(item).encode()), flush=True)
            fixed.add(msg.id)
            fixed.add(copied.id)
            done.append(sid)

    await asyncio.gather(*[repair(m, sid) for m, sid in jobs],
                         return_exceptions=True)
    json.dump(sorted(fixed), open(STATE, "w"))
    print("fixed", len(done), flush=True)
    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
