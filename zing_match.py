#!/usr/bin/env python3
"""Match YidMusic songs to Zing artists (zing-artists.json: 2597 artists,
enName/heName/image). Canonical name = heName so EN+HE variants land on ONE
singer page; artist photo from Zing. Ingests updates only."""
import json, os, re, subprocess, tempfile, unicodedata, collections

WORKER = "https://yidmusic."+"dispatch-"+"avrumy500"+".workers.dev"
HERE = os.path.dirname(os.path.abspath(__file__))

def norm(x):
    x = unicodedata.normalize("NFKD", (x or "").lower())
    x = re.sub(r"^(הרב|רבי|rabbi)\s+", "", x.strip())
    return re.sub(r"[^a-z0-9\u0590-\u05ff]+", " ", x).strip()

zing = json.load(open(os.path.join(HERE, "zing-artists.json")))["artists"]
by_name = {}
for a in zing:
    for n in (a.get("enName"), a.get("heName")):
        k = norm(n)
        if k and k not in by_name:
            by_name[k] = a

# known spelling variants seen in source metadata
ALIAS = {
    "michoel schnitzler": "מיכאל שניצלער", "avraham fried": "אברהם פריעד",
    "lipa schmeltzer": "ליפא שמעלצער", "beri weber": "בערי וועבער",
    "mordechai werdyger": "מרדכי ווערדיגער", "shloime gertner": "שלומי גערטנער",
    "levy falkowitz meilech braunstein the shira": "לוי פאלקאוויטש",
    "motti ilowitz": "מאטי אילאוויטש", "chaim green": "חיים גרין",
}
for k, v in ALIAS.items():
    if norm(v) in by_name:
        by_name[k] = by_name[norm(v)]

def curl_json(url, data=None, secret=None):
    cmd = ["curl", "-s", "--max-time", "180", "-A", "Mozilla/5.0"]
    tmp = None
    if secret:
        cmd += ["-H", "x-secret: " + secret, "-H", "Content-Type: application/json"]
    if data:
        tmp = tempfile.NamedTemporaryFile("wb", delete=False)
        tmp.write(data); tmp.close()
        cmd += ["--data-binary", "@" + tmp.name]
    cmd.append(url)
    try:
        return json.loads(subprocess.run(cmd, capture_output=True, timeout=200).stdout)
    finally:
        if tmp: os.unlink(tmp.name)

def match(name):
    if not name or name == "YidMusic":
        return None
    return by_name.get(norm(name))

if __name__ == "__main__":
    _sec = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),".ingest_secret")).read().strip()
    songs = curl_json(WORKER + "/api/songs", secret=_sec)
    updates, matched_songs, matched_names = [], 0, collections.Counter()
    title_names = []
    for a in zing:
        for n in (a.get("enName"), a.get("heName")):
            k = norm(n)
            if len(k) >= 7 and " " in k:
                title_names.append((k, a))
    for s in songs:
        names = s.get("artists") or ([s["artist"]] if s.get("artist") else [])
        # no singer in source, but singer named in the title -> his page
        if not names or names == ["YidMusic"]:
            t = " " + norm(s.get("title")) + " "
            for k, a in title_names:
                if " " + k + " " in t and norm(s.get("title")) != k:
                    names = [a.get("heName") or a.get("enName")]
                    break
        # split joined strings the app splits client-side
        parts = []
        for n in names:
            parts += [p.strip() for p in re.split(r"\s+(?:&|ft\.?|feat\.?|~|x)\s+", str(n), flags=re.I) if p.strip()]
        canon, img, img_for, zing_id = [], None, None, None
        for p in parts:
            a = match(p)
            if a:
                matched_names[p] += 1
                cname = a.get("heName") or a.get("enName")
                if cname not in canon:
                    canon.append(cname)
                if not img and a.get("image"):
                    img, img_for, zing_id = a["image"], cname, a["id"]
            elif p not in canon:
                canon.append(p)
        if img or canon != parts:
            matched_songs += 1 if img else 0
            u = {"id": s.get("rid") or s["id"], "artist": canon[0] if canon else s.get("artist"),
                 "artists": canon or parts}
            if img:
                u["artist_img"] = img; u["artist_img_for"] = img_for; u["zing_id"] = zing_id
            updates.append(u)
    print(f"songs={len(songs)} updates={len(updates)} with_zing_photo={matched_songs}")
    print("top matched:", matched_names.most_common(10))
    secret = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),".ingest_secret")).read().strip()
    for i in range(0, len(updates), 200):
        print(curl_json(WORKER + "/api/ingest",
                        data=json.dumps(updates[i:i+200], ensure_ascii=False).encode(),
                        secret=secret))
