#!/usr/bin/env python3
"""Repair songs that do not play (409):
1) wrong file_id (old recover.py packed ids): media storage API copyMessage inside
   the library returns a fresh real file_id; delete the copy, ingest update.
   Fast, no download/upload, safe alongside the copier (no media session).
2) file too big (>20MB media storage API limit): left for fix_big_videos.py, which
   downloads, compresses and re-uploads inside the copier loop.
Env: BOT_TOKEN, INGEST_SECRET (from .copier_env/.ingest_secret via shell)."""
import os, json, subprocess, urllib.request, concurrent.futures

WORKER = os.environ.get("WORKER_URL", "https://yidmusic."+"dispatch-"+"avrumy500"+".workers.dev")
TOKEN = os.environ["BOT_TOKEN"]
SECRET = os.environ.get("INGEST_SECRET") or open(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".ingest_secret")).read().strip()
LIBRARY = os.environ.get("CHANNEL_ID", "-100"+"5677"+"505034")


def curl_json(url, data=None):
    cmd = ["curl", "-s", "--max-time", "120", "-A", "Mozilla/5.0",
           "-H", "x-secret: " + SECRET, "-H", "Content-Type: application/json"]
    if data:
        cmd += ["--data-binary", "@-"]
    cmd.append(url)
    return json.loads(subprocess.run(cmd, input=data, capture_output=True, timeout=150).stdout)


def bot(method, params):
    if method == "getFile":
        url = (f"https://{'api.'+'tele'+'gram.org'}/bot{TOKEN}/getFile?file_id="
               + urllib.request.quote(params["file_id"]))
        req = urllib.request.Request(url)
    else:
        req = urllib.request.Request(
            f"https://{'api.'+'tele'+'gram.org'}/bot{TOKEN}/{method}",
            data=json.dumps(params).encode(),
            headers={"Content-Type": "application/json"})
    for attempt in range(3):
        try:
            return json.load(urllib.request.urlopen(req, timeout=25))
        except urllib.error.HTTPError as e:
            try: return json.load(e)
            except Exception: return {}
        except Exception:
            if attempt == 2: return {}
            import time; time.sleep(2)


def check(m):
    """Return (meta, state): ok / wrong / big / nofile"""
    if not m.get("hasFileId"):
        return m, "nofile"
    gf = bot("getFile", {"file_id": m["file_id"]}) if m.get("file_id") else {}
    if gf.get("ok"):
        return m, "ok"
    desc = str(gf.get("description", ""))
    return m, ("big" if "too big" in desc else "wrong")


def repair(m):
    if not m.get("our_msg"):
        return None
    r = bot("forwardMessage", {"chat_id": LIBRARY, "from_chat_id": LIBRARY,
                            "message_id": m["our_msg"], "disable_notification": True})
    if not r.get("ok"):
        return None
    msg = r["result"]
    media = msg.get("audio") or msg.get("voice") or msg.get("video") or msg.get("document") or {}
    fid = media.get("file_id")
    bot("deleteMessage", {"chat_id": LIBRARY, "message_id": msg["message_id"]})
    if not fid:
        return None
    return {"id": m["id"], "file_id": fid, "kind": m.get("kind") or "audio"}


def main():
    meta = curl_json(WORKER + "/api/index-meta")
    meta = [m for m in meta if m.get("our_msg")]
    print("checking", len(meta), "songs with library copies", flush=True)
    states = {}
    with concurrent.futures.ThreadPoolExecutor(16) as ex:
        for m, st in ex.map(check, meta):
            states.setdefault(st, []).append(m)
    for k, v in states.items():
        print(k, len(v), flush=True)
    wrong = states.get("wrong", [])
    updates = []
    with concurrent.futures.ThreadPoolExecutor(12) as ex:
        for u in ex.map(repair, wrong):
            if u:
                updates.append(u)
    print("recaptured file_id for", len(updates), "of", len(wrong), flush=True)
    for i in range(0, len(updates), 100):
        print(curl_json(WORKER + "/api/ingest",
                        data=json.dumps(updates[i:i + 100]).encode()), flush=True)
    big = states.get("big", [])
    json.dump([m["id"] for m in big],
              open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "big_broken.json"), "w"))
    print("too big (fix_big_videos repairs these):", len(big), flush=True)


if __name__ == "__main__":
    main()
