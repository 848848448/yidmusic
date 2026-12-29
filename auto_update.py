#!/usr/bin/env python3
"""YidMusic auto-updater — NO secrets, NO KV/D1, owner copies nothing.

Route: public Telegram previews t.me/s/<channel> for all his music channels.
Playable video/audio posts are merged into seed.json (served directly from
Telegram CDN through the worker /api/stream proxy; source channel is stripped
by the API/UI). If anything new/changed is found: rebuild + redeploy dispatch
(the yeshiva315 worker proxies dispatch, so it updates too) + verify live.

The worker ALSO self-scrapes previews every 15 min (build.py freshPreview),
so new songs appear even between runs of this script. This script is the
durable backup: it bakes new songs into seed.json so they survive even if a
preview page later disappears.

Channels with preview disabled (protected content) return 0 posts publicly:
Yiddish_Music_Playlist and ExpressMusicDrops (checked 2026-12-28). They are
polled every run; the moment preview opens, their songs flow in. Until then
their audio needs the Vault copier (api_hash + bot token) — no public route.

Usage: auto_update.py [--dry-run] [--force-deploy]
State: auto_state.json (last check, per-channel playable counts, new ids).
"""
import json, os, subprocess, sys, time, urllib.request

HERE = "/home/hatch/workspace/yidmusic"
sys.path.insert(0, HERE)
from refresh_seed import fetch, parse_page, parse_artists  # noqa: E402

CHANNELS = {
    "Yiddish_Music_Videos": "Yiddish Music Videos",
    "Yiddish_Music_Lyrics": "Yiddish Music Lyrics",
    "YiddisheMusic": "אידישע מוזיק",
    "Yiddish_Music_Playlist": "Yiddish Music Playlist",
    "ExpressMusicDrops": "Express Music Drops",
    "JewasityMusic": "JewasityMusic",
    "Weddingstodownload": "Weddingstodownload",
    "MusicOnTime": "MusicOnTime",
    "YnMusic3": "מוזיקה דתית",
    "YnMusicGroup2": "מוזיקה דתית הקבוצה",
    "YnRemix": "מוזיקה דתית רמיקסים",
    "danielrmusic4": "מוזיקה דתית קליפים",
    "Yiddishcarmusic": "שטייטע קאר Music",
    "Yiddish_Music": "אידישע מוזיק",
}
DRY = "--dry-run" in sys.argv
FORCE = "--force-deploy" in sys.argv


def scrape_first_pages():
    """Latest page per channel (new posts land here). Returns (items, counts)."""
    items, counts = {}, {}
    for uname, cname in CHANNELS.items():
        try:
            import re
            got = [x for x in parse_page(fetch(f"https://t.me/s/{uname}"), uname, cname)
                   if x.get("video") and not re.search(
                       r"Find the lyrics|Are you looking|join (our|the)|subscribe",
                       x["title"], re.I)]
        except Exception as e:
            print(uname, "fetch err", e)
            got = []
        counts[uname] = len(got)
        for it in got:
            items[it["id"]] = it
        print(uname, "playable on latest page:", len(got))
    return items, counts


def main():
    seed = json.load(open(f"{HERE}/seed.json"))
    by_id = {x["id"]: x for x in seed}
    fresh, counts = scrape_first_pages()
    new_ids, changed_ids = [], []
    for id_, it in fresh.items():
        old = by_id.get(id_)
        if old is None:
            it["artists"] = parse_artists(it)
            it["artist"] = it["artists"][0]
            by_id[id_] = it
            new_ids.append(id_)
        elif old.get("video") != it.get("video") or (it.get("cover") and old.get("cover") != it["cover"]):
            old["video"] = it["video"]
            if it.get("cover"):
                old["cover"] = it["cover"]
            if it.get("date"):
                old["date"] = it["date"]
            changed_ids.append(id_)
    state = {
        "checked": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "counts": counts,
        "new": new_ids,
        "changed": changed_ids,
        "seed_total": len(by_id),
        "playable": sum(bool(x.get("video")) for x in by_id.values()),
    }
    print(json.dumps(state, ensure_ascii=False))
    if DRY:
        print("dry-run: nothing written/deployed")
        return
    json.dump(state, open(f"{HERE}/auto_state.json", "w"), ensure_ascii=False, indent=1)
    if not new_ids and not changed_ids and not FORCE:
        print("no new songs; no deploy needed (worker self-scrape still live)")
        return
    merged = sorted(by_id.values(),
                    key=lambda x: (x.get("date") or "", x.get("msg_id") or 0), reverse=True)
    json.dump(merged, open(f"{HERE}/seed.json", "w"), ensure_ascii=False)
    subprocess.run([sys.executable, f"{HERE}/build.py"], check=True)
    subprocess.run(["node", "--check", f"{HERE}/worker.js"], check=True)
    subprocess.run([sys.executable, f"{HERE}/deploy.py"], check=True)
    for url in ("https://yidmusic.dispatch-avrumy500.workers.dev/api/status",
                "https://yidmusic.yeshiva315.workers.dev/api/status"):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            print(url, r.read().decode())


if __name__ == "__main__":
    main()
