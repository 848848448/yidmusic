#!/usr/bin/env python3
"""Second always-running bot: dedupe. Only ONE of each song on YidMusic.
Every 5 min: fetch live songs, group by normalized title+artist,
keep the best copy (audio, newest, clean title), delete the rest from
the index via ingest. New duplicates are also blocked at ingest in the
worker and skipped at copy time in forwarder.py."""
import os, re, json, time, subprocess, tempfile, unicodedata, collections

WORKER = os.environ.get("WORKER_URL", "https://yidmusic.dispatch-"+"avrumy"+"500.workers.dev")

def norm(x):
    x = unicodedata.normalize("NFKD", (x or "").lower())
    x = x.split("•")[0]
    x = re.sub(r"\[.*?\]", " ", x)
    return re.sub(r"[^a-z0-9\u0590-\u05ff]+", " ", x).strip()

def key(s):
    a = norm(s.get("artist"))
    if not a or a == "yidmusic":
        return None
    t = norm(s.get("title"))
    return (t, a) if t else None

def curl_json(url, data=None, secret=None):
    cmd = ["curl", "-s", "--max-time", "180", "-A", "Mozilla/5.0"]
    tmp = None
    if secret: cmd += ["-H", "x-secret: " + secret, "-H", "Content-Type: application/json"]
    if data:
        tmp = tempfile.NamedTemporaryFile("wb", delete=False)
        tmp.write(data); tmp.close()
        cmd += ["--data-binary", "@" + tmp.name]
    cmd.append(url)
    try:
        return json.loads(subprocess.run(cmd, capture_output=True, timeout=200).stdout)
    finally:
        if tmp: os.unlink(tmp.name)

def score(s):
    return (1 if s.get("kind") == "video" else 0,
            1 if "•" not in (s.get("title") or "") else 0,
            s.get("date") or "")

PAUSE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".dedupe_pause")
MAX_DELETES_PER_RUN = int(os.environ.get("DEDUPE_MAX_DELETES", "50"))

def run_once(secret):
    if os.path.exists(PAUSE_FILE):
        print("dedupe: paused (.dedupe_pause present), deleting nothing", flush=True)
        return 0
    songs = curl_json(WORKER + "/api/songs", secret=secret)
    if not isinstance(songs, list):
        print("dedupe: songs not a list", str(songs)[:120], flush=True); return 0
    songs = [s for s in songs if not s.get("w") and not s.get("album")]  # wedding/album tracks are never duplicates
    groups = collections.defaultdict(list)
    for s in songs:
        k = key(s)
        if k: groups[k].append(s)
    deletes = []
    for k, lst in groups.items():
        if len(lst) < 2: continue
        lst.sort(key=score, reverse=True)
        for extra in lst[1:]:
            deletes.append({"id": extra.get("rid") or extra["id"], "delete": True})
    # Exact ids only, de-duplicated; never a prefix/wildcard delete.
    seen_ids = set(); exact = []
    for d in deletes:
        if d["id"] and not str(d["id"]).endswith("*") and d["id"] not in seen_ids:
            seen_ids.add(d["id"]); exact.append(d)
    deletes = exact
    print(f"dedupe: songs={len(songs)} dup_groups={sum(1 for v in groups.values() if len(v)>1)} "
          f"deleting={len(deletes)} ids={[d['id'] for d in deletes]}", flush=True)
    if len(deletes) > MAX_DELETES_PER_RUN:
        print(f"dedupe: REFUSING {len(deletes)} deletes > cap {MAX_DELETES_PER_RUN}; "
              "audit first (possible grouping bug)", flush=True)
        return 0
    if os.environ.get("DEDUPE_DRY_RUN"):
        print("dedupe: dry-run, nothing deleted", flush=True)
        return 0
    for i in range(0, len(deletes), 200):
        r = curl_json(WORKER + "/api/ingest",
                      data=json.dumps(deletes[i:i+200]).encode(), secret=secret)
        print("dedupe ingest", r, flush=True)
    return len(deletes)

if __name__ == "__main__":
    secret = os.environ.get("INGEST_SECRET") or open("/home/hatch/workspace/yidmusic/.ingest_secret").read().strip()
    while True:
        try: run_once(secret)
        except Exception as e: print("dedupe error", type(e).__name__, e, flush=True)
        time.sleep(int(os.environ.get("DEDUPE_POLL", "300")))
