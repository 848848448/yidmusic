#!/usr/bin/env python3
"""Refresh seed.json with the newest music.
Real dates, real video thumbs (not emoji/black placeholders), all pages.
Audio without a playable file stays a lyrics entry until the library
copier copies it. No KV/D1."""
import json, re, html, time, urllib.request, os

CHANNELS = {
    "Yiddish_Mu"+"sic_Videos": "Yiddish Mu"+"sic Videos",
    "Yiddish_Mu"+"sic_Lyrics": "Yiddish Mu"+"sic Lyrics",
    "Yiddis"+"heMusic": "אידישע מוזיק",
}
UA = {"User-Agent": "Mozilla/5.0"}

def fetch(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read().decode("utf-8", "ignore")

def strip_tags(s):
    s = re.sub(r"<br\s*/?>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(s).strip()

def parse_page(page, uname, cname):
    out = []
    parts = re.split(r'data-post="', page)[1:]
    for p in parts:
        m = re.match(r'([^"/]+)/(\d+)"', p)
        if not m:
            continue
        mid = int(m.group(2))
        # text
        tm = re.search(r'tg'+r'me_widget_message_text[^>]*>(.*?)</div>', p, re.S)
        text = strip_tags(tm.group(1)) if tm else ""
        # video file
        vm = re.search(r'<video[^>]+src="([^"]+)"', p)
        video = html.unescape(vm.group(1)) if vm else None
        # cover: video thumb / photo background first, never emoji
        cover = None
        for pat in (r'tg'+r'me_widget_message_video_thumb" style="background-image:url\(\'([^\']+)\'\)',
                    r'tg'+r'me_widget_message_photo_wrap[^>]*style="[^"]*background-image:url\(\'([^\']+)\'\)',
                    r'class="tg'+'me_widget_message_photo"[^>]*><img src="([^"]+)"'):
            cm = re.search(pat, p)
            if cm and "emoji" not in cm.group(1):
                cover = html.unescape(cm.group(1)); break
        dm = re.search(r'datetime="([^"]+)"', p)
        date = dm.group(1) if dm else None
        has_audio = "tg"+"me_widget_message_audio" in p or "tg"+"me_widget_message_voice" in p or "audio_player" in p
        if not text and not video:
            continue
        # skip pure announcements (no media, no music markers)
        if uname != "Yiddish_Mu"+"sic_Lyrics" and not video and not cover and not re.search(r"🎧|🎙|🎵|ניגון|ווערטער", text):
            continue
        title = (text.split("\n")[0] if text else cname)[:160]
        out.append({
            "id": f"{uname}/{mid}", "channel": cname, "title": title,
            "text": text[:900], "video": video, "cover": cover,
            "kind": "video" if video else ("audio" if has_audio else "lyrics"),
            "src": f"https://{'t'+'.me'}/{uname}/{mid}", "date": date, "msg_id": mid,
        })
    return out

def parse_artists(item):
    t = item["title"]
    arts = []
    m = re.search(r"🎙\s*#?([^\s💿📀✍🎧]+(?:_[^\s💿📀✍🎧]+)*)", item["text"])
    if m:
        arts = [m.group(1).replace("_", " ")]
    if not arts and "•" in t:
        a = t.split("•", 1)[1]
        a = re.split(r"🎧|📝|Credit", a)[0].strip(" -–")
        if a:
            arts = [x.strip() for x in re.split(r"\s+-\s+|\s*&\s*|\s+און\s+", a) if x.strip()]
    arts = [re.sub(r"^(הרב|המנגן|הבדחן|החזן)\s+", "", a).strip() for a in arts]
    arts = ["מאטי אילאוויטש" if a == "מאטי איליאוויטש" else a for a in arts]
    return arts or ["YidMusic"]

def main():
    old = {x["id"]: x for x in json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"seed.json")))}
    items = {}
    for uname, cname in CHANNELS.items():
        before = None
        for page_no in range(60):
            url = f"https://{'t'+'.me'}/s/{uname}" + (f"?before={before}" if before else "")
            try:
                page = fetch(url)
            except Exception as e:
                print(uname, "fetch err", e); break
            got = parse_page(page, uname, cname)
            if not got:
                break
            new = 0
            for it in got:
                if it["id"] not in items:
                    items[it["id"]] = it; new += 1
            print(uname, "page", page_no, "got", len(got), "new", new, "total", len(items))
            smallest = min(x["msg_id"] for x in got)
            if before is not None and smallest >= before:
                break
            before = smallest
            if smallest <= 1:
                break
            time.sleep(0.4)
    # merge: keep old artist enrichment, prefer fresh cover/date/video
    merged = []
    for id_, it in items.items():
        o = old.get(id_, {})
        it["artists"] = o.get("artists") or parse_artists(it)
        it["artist"] = it["artists"][0]
        if not it["cover"] and o.get("cover") and "emoji" not in o["cover"]:
            it["cover"] = o["cover"]
        merged.append(it)
    # keep old items not seen in preview (e.g. deleted there) only if playable
    for id_, o in old.items():
        if id_ not in items and o.get("video"):
            merged.append(o)
    # cleanup: bidi junk, announcements, duplicates (lyrics+video of same song -> one playable with lyrics)
    for it in merged:
        it["artists"]=[re.sub(r"[\u200e\u200f\u2066-\u2069\ufe0f]","",a).strip() for a in it["artists"]]
        it["artists"]=[a for a in it["artists"] if a] or ["YidMusic"]
        it["artist"]=it["artists"][0]
    merged=[x for x in merged if x.get("video") or not re.search(r"Find the lyrics|Are you looking|join (our|the)|subscribe|t\.me/", x["title"], re.I)]
    def key(x):
        t=re.sub(r"🎧|📝|ווערטער|Credit.*$","",x["title"]); t=t.split("•")[0]
        t=re.sub(r"[^\w ]","",t).strip().lower()
        return (t,x["artists"][0])
    best={}
    for x in merged:
        k=key(x); cur=best.get(k)
        score=lambda y:(bool(y.get("video")),bool(y.get("cover")),len(y.get("text") or ""),y.get("date") or "")
        if cur is None or score(x)>score(cur):
            if cur and len(cur.get("text") or "")>len(x.get("text") or ""): x={**x,"text":cur["text"]}
            best[k]=x
        elif len(x.get("text") or "")>len(cur.get("text") or ""):
            cur["text"]=x["text"]
    merged=list(best.values())
    merged.sort(key=lambda x: (x.get("date") or "", x["msg_id"]), reverse=True)
    json.dump(merged, open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"seed.json"), "w"), ensure_ascii=False)
    from collections import Counter
    print("TOTAL", len(merged), Counter(x["kind"] for x in merged),
          "playable", sum(bool(x.get("video")) for x in merged),
          "cover", sum(bool(x.get("cover")) for x in merged),
          "date", sum(bool(x.get("date")) for x in merged),
          Counter(x["channel"] for x in merged))

if __name__ == "__main__":
    main()
