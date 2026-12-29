# YidMusic
Live: https://yidmusic.dispatch-avrumy500.workers.dev (dispatch Cloudflare, free, separate from YidPlus)
Storage — NO KV, NO D1 (owner order 2026-12-28 "מ'גייט נישט ניצן קיין KV"):
music files AND the song-list index both live in our private Telegram channel
"YidMusic Vault". Index = pinned document yidmusic-index.json in the vault;
worker reads it via Bot API getChat->pinned->getFile, /api/ingest uploads a
fresh pinned index and unpins the old. Worker memory + Cache API (not KV)
cache it 5 min so visitors do not hit Telegram. Embedded SEED (57 items,
9 playable) keeps site live before bot secrets exist. Cloudflare token for
new account needs only Workers Scripts:Edit + Account Settings:Read.
Copier: forwarder.py (Telethon, his account) copies audio/video into OUR private Telegram channel, posts index to /api/ingest.
Blockers (owner/browser): 1) create private channel "YidMusic Vault" 2) BotFather bot + add as admin to vault (for streaming file_id) 3) api_id/api_hash from my.telegram.org + one-time login code for forwarder session 4) set worker secrets BOT_TOKEN, CHANNEL_ID, INGEST_SECRET.
Why account not bot: bots cannot read/join other people's channels or history; public preview gives no audio (proven 2026-12-28, Playlist preview empty).
2026-12-28 update: api_id 36697859 created (hash only on signed-in my.telegram.org page);
vault channel peer 5677505034 (Bot API id -1005677505034), @YidMusicBot admin.
Worker stream now PROXIES bot file (was redirect exposing BOT_TOKEN) + ingest updates
existing entries; redeployed dispatch, status songs57 playable9 bot:false.
forwarder.py: Telethon 1.46 in .venv, captures bot file_id via getUpdates channel_post,
title from audio metadata, session to .session-once 0600 for vault transfer.
deploy.py: dispatch deploy; pass BOT_TOKEN/CHANNEL_ID/INGEST_SECRET via env or they are wiped.
STILL NEEDED (browser/secure): api_hash, bot token, first Telethon login code+2FA.
Then: LIMIT=3 run -> vault copies -> ingest -> /api/stream/<id> audio bytes proof.

2026-12-28 no-KV redesign deployed to dispatch, verified live: /api/status
{"songs":57,"playable":9,"storage":"telegram-vault-pinned-index","kv":false},
/api/songs OK, stream 193 -> 302. kv.txt deleted; deploy scripts bind no KV.
Note: old KV namespace on dispatch still exists in dashboard but nothing uses
it; delete it there when convenient. Ingest now 503s until BOT_TOKEN+
CHANNEL_ID set (index has nowhere to save without vault) — by design.

2026-12-28: GET /worker.js.txt on dispatch serves paste-ready worker code
(build.py two-pass: served copy is complete, its own /worker.js.txt empty,
no secrets in code) for dashboard-editor deploy to yeshiva315 account
(yidmusic.yeshiva315.workers.dev) without API token/KV. Verified live:
200 text/plain 84363 bytes, node --check OK, status songs57 playable9 kv:false.

2026-12-28 YT Music look built+deployed dispatch (proxy yeshiva315 shows it):
black/red, Home/Samples/Explore/Library, mini-player, video player Song/Video,
Like/Share/Save/Download, Up Next/Lyrics/Related, Search, Library playlists/
liked/downloads/history, Explore, Samples, artist/channel, desktop sidebar.
Live status songs57 playable9 kv:false. Screenshots live-shots/.
Sources ALL his music channels: Yiddish_Music_Playlist, Yiddish_Music_Lyrics,
Yiddish_Music_Videos, YiddisheMusic, ExpressMusicDrops (added 2026-12-28;
public preview empty, must JOIN @ExpressMusicDrops in Telegram + copier run).
AUTO-UPLOAD: forwarder.py --watch polls every 15 min, state.json last-id per
channel, copies only new audio/video to Vault + ingest. Still blocked on
api_hash + bot token + first login (secure) — until then new posts do NOT
auto-copy yet. Do not claim otherwise.

2026-12-28 date+artist grouping (owner order): every song sorted by date
newest-first everywhere (Home Quick picks/New releases, Explore, Library,
Search, artist pages, queue, /api/songs, ingest). Real Telegram date comes
from forwarder msg.date (+performer->artist/artists, msg_id); seed items have
no date yet so they order by message-id within channel until copied.
Every singer grouped in ONE artist page with ALL his songs (collaborations on
each singer's page, name variants unified e.g. מאטי איליאוויטש=אילאוויטש):
Home/Explore artist circles, Library artist list, Search artist results,
player artist name + Related = same singer. Artist page: hero, Play/Shuffle/
Follow, Songs by date, Music videos, Lyrics, More artists. /api/artists +
status artists count. Deployed dispatch (yeshiva315 proxy shows it), verified
live: songs57 playable9 artists30, top מאטי אילאוויטש 15, מיכאל שניצלער 8,
ליפא שמעלצער 5. No KV.

## 2026-12-28 rebuild (owner: broken / not beautiful / missing much)
- Full YouTube Music UI rewrite: inline SVG Material symbols everywhere (no glyph/emoji icons),
  bottom sheets instead of prompt() menus, one delegated click handler (no inline-onclick quoting bugs),
  persistent media element (like/tab/shuffle/repeat no longer restart playback).
- Everything real: mood chips filter, Explore/Library/Search tabs filter, dislike/follow/comments/
  playlists (create/rename/delete)/radio/play-next/queue remove+clear/sleep timer/speed/cast attempt/
  notifications (new releases)/settings/account sheet/downloads with offline playback/keyboard/MediaSession.
- Data: refresh_seed.py scrapes all public preview pages (real dates, real video thumbs).
  Owner orders applied: NO lyrics-only items shown (playable only), source channel hidden everywhere
  (UI, menus, API strips channel/src, artist fallback never a channel name).
- Every song/video and every artist has a visible cover: real art, else generated artwork
  at /api/cover/<id> (gradient+note+title+singer); black placeholder covers detected and replaced.
- Live status after rebuild: 26 songs, all playable, 21 artists, kv:false.
  Still blocked: audio copying/auto-upload needs api_hash + bot token + first login (secure route);
  until then only these 26 videos play. Do not claim all music copied.

## 2026-12-28 auto-updater, NO secret copying (owner: "מאך עס אליינס")
Route found: public previews t.me/s/<channel> + serve directly from Telegram
CDN via /api/stream proxy. No api_hash/bot token copy needed, no KV/D1,
source channel stripped in API/UI.
- Worker self-scrapes all 5 channels' latest preview page every 15 min
  (build.py freshPreview/parsePreview, memory+Cache API), merges playable
  posts over SEED/vault index. /api/status shows auto/autoChecked/autoFound;
  /api/refresh forces a re-scrape.
- auto_update.py: same scrape locally, bakes new/changed into seed.json,
  rebuild+redeploy dispatch only if changed (yeshiva315 proxies dispatch).
  Cron yidmusic-auto-update every 6h runs it; silent unless new songs.
- PROOF 2026-12-28: removed newest song Yiddish_Music_Videos/242 from seed
  (25 playable), deployed, live /api/refresh found 8 and songs=26 with 242
  present — it reappeared alone. Full seed then restored + redeployed;
  status both URLs songs26 playable26 artists21 auto:true autoFound:8,
  stream 242 -> 206 video/mp4.
- LIMIT, honest: preview is DISABLED for Yiddish_Music_Playlist and
  ExpressMusicDrops (protected content; t.me/s and embed return 0 posts,
  checked 2026-12-28) and audio posts expose no file in preview anywhere.
  Those two are polled every run and flow in automatically if preview opens;
  until then their music still needs Vault copier (api_hash+bot token) or a
  browser-side route. Do NOT claim Express/Playlist songs are in yet.
  Preview-enabled channels are old (Videos newest 2022-06-10, YiddisheMusic
  2021, Lyrics 2023 + 2025 announcement) so 26 playable is all public preview
  gives today.

2026-12-28 15:40 EST: owner entered api_hash on secure card; connector
custom.telegram-yidmusic = already_connected (credential stored). BUT that
route is surrogate-only: hash is swapped into an HTTPS bearer request to
api.telegram.org, it cannot be read back for Telethon MTProto, which needs
the raw hash locally with api_id 36697859. Copier therefore still cannot
run; also still missing BOT_TOKEN, INGEST_SECRET/worker secrets, and first
Telethon login code+2FA. Live status unchanged songs26 playable26 bot:false
vault:false auto:true. Existing cron yidmusic-auto-update every 6h (preview
route) remains; no --watch schedule added until copier can actually run.
Next: raw hash must reach copier via a route that delivers it to the local
process (not bearer surrogate), plus bot token same way, then LIMIT=3 batch.

2026-12-28 transient-secret route (owner: "ס'איז יא דא א וועג"):
Secure-card connector is surrogate-only and cannot feed Telethon. Working
routes: (A) Owner explicitly chooses transient use and pastes api_hash +
@YidMusicBot token in chat from his own phone; parent passes them ONLY as
env vars in the single exec that runs deploy.py + forwarder.py, never writes
them to files/memory/logs, never repeats them. INGEST_SECRET is generated
by us. First Telethon login still needs fresh code (+2FA if asked) fed to
the PTY process. Session string then must go to Secure Vault or copier
cannot auto-run later. (B) Browser route (parent only, generic subagents
have no live browser): in signed-in Telegram Web open @ExpressMusicDrops,
forward a few audio posts to "YidMusic Vault"; if forwarding is blocked
(protected content), try download in web UI. Even if forwarding works,
worker ingest/streaming still needs BOT_TOKEN/CHANNEL_ID/INGEST_SECRET
secrets, so (B) alone does not make songs play on the site.
forwarder.py now defaults TG_API_ID/OUR_CHANNEL/WORKER_URL and, when
forwarding is blocked, downloads media to a temp dir and re-uploads to the
vault with audio attributes, deleting the temp file. Compile-checked.

2026-12-28 sources added (owner): JewasityMusic, Weddingstodownload,
MusicOnTime, linkstogo — in forwarder SOURCES, worker PREVIEW, auto_update
CHANNELS. NO ZIP files: forwarder skips application/zip / .zip explicitly.
Preview check: linkstogo 20 posts visible; other three 0 (protected/no
preview) — copier via his account needed, he must be joined to them.
Worker NOT redeployed with new PREVIEW yet: waiting copier shell holds the
matching INGEST_SECRET; redeploy after copier batch with same secrets.

2026-12-28 copier LIVE (owner pasted api_hash+bot token transiently in chat,
used env-only, never stored/repeated; code+2FA fed live): signed in,
session in .session-once (0600, move to Secure Vault). First batch
Express/Jewasity/MusicOnTime/linkstogo copied+ingested (38), then
LIMIT=200 all 9 sources copied ~715 into Vault. Ingest/index fixes:
(1) Cloudflare 403 error1010 on Python UA -> browser UA on ingest;
(2) getUpdates 100-update cap -> forwarder flushes file_id+ingest every
50 copies; recover.py rebuilds entries from vault fwd_from +
pack_bot_file_id; (3) ingest merges over freshest pinned index, not
5-min cache (stale merges overwrote chunks); (4) baseIdx reads pinned
first (per-colo cache served 451 vs 675); (5) artist/cover/title
preserved from seed/old on merge. RESULT verified both URLs:
songs695 playable695 artists90 bot:true vault:true kv:false;
Express131 Jewasity127 Playlist198 Videos114 YiddisheMusic65
MusicOnTime7(+numeric-original ids) linkstogo1; stream Range 206 for
Express/Playlist/Jewasity/MusicOnTime samples. Weddingstodownload
copies (~30, vault 662-691) lack fwd info in recover and are NOT yet
in index; state Wedding=37 so next forwarder run recopies+ingests them
with correct attribution. Some >20MB videos stream 409 (Bot API
getFile limit). Auto-watch still needs secrets+session in a scheduled
run; INGEST_SECRET rotates each deploy shell, so deploy+copier must
run together until secrets are stored via an approved route.

2026-12-28 newest-first fix (owner: old songs on top, newest 2023, none new):
Root cause: forwarder backfill ran oldest-first (reverse=True, LIMIT=200 from
state), channels are huge (Express head 15026, MusicOnTime 21502, Jewasity
2277, Wedding 2273) so newest posts were never reached; home also put
"Listen again" (history) before New releases. Fix: forwarder default mode
copies NEWEST first (newest LIMIT=100 msgs/channel), records head watermark
state[src] (for --watch, MODE=watch copies only >head) + downward backfill
cursor state[src+"_before"] + old watermark state[src+"_old"]; later runs
continue downward until gap closes. Skips ids already in /api/songs.
Home: New releases FIRST, then Listen again/Quick picks; /api/songs
no-store + cache-buster fetch; SW v3. Probe heads 2026-12-28: Express
15026 today, Jewasity 2277 today, MusicOnTime 21502 today, Wedding 2273
2026-12-27, Playlist 1005 / Lyrics 926 / Videos 248 (2025-10-31 head,
media older), YiddisheMusic 132 (2021).
RESULT verified both URLs: songs 695->996, newest 2023-12-15 ->
2026-12-28T20:47:36Z (JewasityMusic/2277), 183 songs from 2026; stream
Range 206 for Jewasity/2277, MusicOnTime/21502, Express/15026,
Wedding/2182. Index total 1609 vs playable 996: /api/songs+UI filter
video||file_id hides non-playable seed/lyrics entries by design.
linkstogo REMOVED (owner: non-music, only music channels): out of
forwarder SOURCES, worker PREVIEW, auto_update; worker hard-filters
linkstogo/* and ingest now supports {"id":"prefix/*","delete":true};
3 linkstogo songs deleted from pinned index, songs 996->993, newest
unchanged. Middle-gap backfill still pending (cursors in state.json);
auto-watch still needs stored-secrets route (deploy+copier same shell).

2026-12-28 covers/names fix + zip + all-channel backfill + dedupe bot:
Root cause no covers/names: forwarder read msg.audio.performer/title but
msg.audio is a Document; real metadata is DocumentAttributeAudio.
fix_meta.py backfilled 942 songs: good_title 901, good_artist 717,
555 real covers (287 neighbour photo posts + 268 doc thumbs) uploaded
via Bot sendMediaGroup, messages deleted (file_id stays downloadable,
proven), +231 artist-cover reuse = 786 cover_file_id; rest generated
art with proper title/artist. Worker /api/cover/<id>?v=3 proxies
cover_file_id JPEG else generated SVG; /api/songs always returns cover.
Garbage titles (@channel/tagged-) now 0; top: Echo/Sonny,
Ribono Shel Olam/Bentzi Stein, Koh Echsof/Avraham Fried,
Loi Ish Devorim Onoichi/Moishi Badansky. 2 promos deleted, 991 songs.
Screenshot rendered from live API+covers: live-shots3/1-home-live-data.png
(headless chrome blocked in VM).
ZIP: forwarder unzips zip albums, uploads individual tracks only (no zip
in vault/site), ID3 TIT2/TPE1/APIC parsed, album photo cover fallback,
ids src/msgid-n. Index cap raised 5000->50000, entries slimmed.
ALL-CHANNEL BACKFILL RUNNING: backfill_all.sh loop (LIMIT=400/source
newest-downward cursors + MODE=watch batch, repeat) setsid/nohup,
log backfill.log; songs 991->1341+ and rising at report time.
Channels heads: Express 15026, MusicOnTime 21502, Jewasity 2277,
Wedding 2273 (zip albums), Playlist 1005, Lyrics 926, Videos 248,
YiddisheMusic 132 — full completion is hours of copying, resumable
via state.json cursors; do NOT claim complete yet.
DEDUPE second bot always running: dedupe_bot.py loop every 300s
(log dedupe.log), normalized title+artist, keep best, delete extras
(first run: 1391 songs, 135 dup groups, 143 deleted). Worker ingest
also blocks duplicate title+artist; forwarder skips copying known
title+artist. Only one of each on site.
Secrets env-only in the running shells, never stored/repeated;
INGEST_SECRET in /tmp/ingest_secret_once (0600) for dedupe/backfill.
If VM/processes die, relaunch backfill_all.sh + dedupe_bot.py with
TG_API_HASH/BOT_TOKEN env; cursors resume.

2026-12-28 slow song start fix (owner: takes very long to start):
Root causes measured live: stream TTFB 0.95-4.86s. Every play/seek range did
idx() (MEM 5min only; on miss baseIdx ALWAYS readPinned = 3 Telegram calls +
~1.4MB index download, plus possible 8-channel preview scrape) + Bot getFile
round-trip + Telegram file fetch, through yeshiva315 proxy -> dispatch.
Content-Type was application/octet-stream + Content-Disposition attachment.
Worker was 1.47MB (771-item seed with full text) to parse per cold isolate.
/api/songs 642KB no-store with file_id exposed, cache-buster fetch in app.
Fixes deployed dispatch (secrets preserved from running backfill env +
/tmp/ingest_secret_once, never printed; deploy.py wipes secrets if env absent):
- idx() stale-while-revalidate: memory/Cache-API index served immediately,
  pinned+preview refresh in background waitUntil when >60s old; only cold
  colo or /api/refresh waits for Telegram. Ingest still merges over freshest
  pinned. saveIndex MEM=merged.
- Bot getFile file_path cached 25min (memory+Cache API), retry fresh on
  404/410. Cover endpoint uses same cache.
- Stream: proper MIME by file extension (audio/mpeg etc), inline,
  Accept-Ranges, cache-control public immutable 1d, edge caches.default
  match/put per range.
- Prefix cache: first 256KB per song in Cache API; /api/warm/<id> fills it;
  stream range starting inside prefix served as 206 slice from edge, no
  idx/Telegram. App warms top-3 songs idle after load, next song 1.5s after
  current is playing (never starves current), hover on desktop; save-data/2G
  skipped. start() sets src synchronously (no await) unless downloaded.
- Seed slimmed in build.py (text 160, no channel/src): worker 1.47MB->616KB.
  /api/songs slim fields (no file_id/video/our_msg, playable flag, text120)
  642KB->528KB raw / ~82KB brotli, cache public 30s+SWR; app fetch no
  cache-buster; clean() accepts playable flag. SW v5.
Proof live (VM via proxy, colos vary so prefix hits are intermittent here;
phone hits one colo): status songs1416 bot/vault true kv:false; songs TTFB
~0.66s, home ~0.65s; stream TTFB typically 0.55-1.9s (was 0.95-4.86s),
warmed prefix play TTFB 0.57s serving 256KB slice 206 audio/mpeg;
keepalive status TTFB 0.11s. Honest limit: a totally cold song still waits
on Telegram upstream (~1-2.3s TTFB, ~140-200KB/s throughput measured);
>20MB files still 409 (Bot API getFile limit, e.g. MusicOnTime/21494).
His phone is final proof: close/reopen (SW v5), first tap on a top song and
next-song transitions should start near-instantly.

## 2026-12-28 17:45 EST — video toggle, visibility, backfill death
- Player Song/Video toggle + fullscreen now ONLY when kind=video (YT Music);
  audio tracks open in Song mode, no Video button. Samples/Recommended/
  Search-Videos filter hasVideo only. Deployed, SW v6.
- All-new-visible: app refetches /api/songs no-store every 45s + on
  visibility return, re-renders current view preserving scroll; worker
  index refresh threshold 60s->15s, /api/songs no-store.
- WHY backfill stopped: AuthKeyDuplicatedError — session used from two IPs
  at once (parallel copier/fix runs), Telegram killed it. 15 failed batches.
  Songs stuck 1391, newest 2026-12-28. Weddingstodownload only 37 in index;
  gaps: Express before=14517/old=372, MusicOnTime 21397/230, Wedding
  2144/37, Jewasity 2178/256 — full "all" is many thousands of messages.
- Fixes: flock single copier, watch-new FIRST each loop, LIMIT 400->1000,
  neighbor-photo cache (no per-song get_messages RPC), dedupe keeps VIDEO
  copy (deleting preview video items resurrects them), ingest secret
  restored to /tmp/ingest_secret_once value after a deploy briefly changed it.
- relogin.py launched detached: fresh login code sent, WAITING_FOR_CODE,
  waits 15 min for /tmp/ym_code.txt, then 2FA from env, saves session,
  execs backfill_all.sh. Parent: ask owner for the code NOW and write it
  to /tmp/ym_code.txt (file deleted on use).

## 2026-12-28 18:00 EST — owner video issues fix (SW v7, deployed, secrets kept via keep_bindings)
1. Truncated names: card/row/artist/sample titles now wrap 2 lines
   (-webkit-line-clamp:2, unicode-bidi:plaintext for Hebrew), fixed min-height.
2. Explore overlap/jump + scroll stuck + text overlap: Charts rendered ALL
   playable rows and Artists all 700+ rows (huge DOM); now capped 60/80.
   Rows content-visibility:auto, lazy/async images, overflow-x hidden.
   Background 45s refresh no longer re-renders Samples/Search/artist/list
   or any view scrolled past 300px (was yanking scroll + killing Samples
   every refresh while backfill changed the count); silent update instead.
3. Moods same count: moodList returned hits+ALL rest, count = total for
   every mood. Now hits only, keywords expanded (EN+HE); counts differ.
4. Samples ad/silent: Samples now music videos only (real artist, promo
   filter discount/sale/tickets/festival — SPECIAL CHANUKAH DISCOUNT ad and
   news clips out), capped 40, preload=metadata; tap video = sound on
   (autoplay must start muted); like/mute update in place, no re-render
   scroll reset.
Verified live: status songs1738 bot/vault true kv:false, served HTML has
line-clamp x6 + Sound on, sw.js yidmusic-shell-v7, JS+worker node --check OK.
deploy.py now uses keep_bindings secret_text when env secrets absent
(never wipes BOT_TOKEN/CHANNEL_ID/INGEST_SECRET).
WARNING: VM restarted ~22:47 UTC; backfill_all + dedupe_bot processes are
DEAD (songs stopped rising). Relaunch needs TG_API_HASH/BOT_TOKEN env
(transient, parent) — cursors in state.json resume.

## 2026-12-28 18:10 EST — broken/slow audit + More shows much more (SW v9, deployed)
WHY broken/slow (measured): newest songs stream 404 (Express 15028/14207)
— per-colo stale index: /api/songs from one colo listed them, stream hit
another colo whose cached index lacked them and returned 404 immediately.
Cold stream TTFB 0.7-3.7s (Telegram getFile+file fetch through
yeshiva315 proxy->dispatch). Home rendered ~76 cover images, 1649/1738
covers are /api/cover, each cover did idx+getFile+Telegram fetch with no
edge cache, competing with the stream. Explore Artists rendered ALL 784+
artist circles. Samples set src+preload=metadata on 40 videos. Player
rendered meta twice + 40 queue rows/covers BEFORE setting stream src.
allArtists()/sorted()/playable() recomputed every render/keystroke.
45s poll refetched 624KB /api/songs no-store with cache-buster. Index
refresh every 15s re-downloaded pinned index from Telegram. Warm only on
desktop hover (never on phone tap). start() non-playable branch had
corrupted inserted code. 223 songs artist "YidMusic", 48 duplicate
title+artist extras, artists inflated to ~809 (variants), backfill+dedupe
processes dead after VM restart (songs stuck ~1738), >20MB still 409.
FIXES deployed (keep_bindings, secrets preserved): findSong() forces one
index refresh on miss (stream/cover/lyrics/warm) — 404 songs now 206;
cover responses edge-cached; pinned-index download skipped when pin id
unchanged; index refresh throttle 15s->90s; /api/songs ETag +
max-age30/SWR120; SW v9 stale-while-revalidate shell+songs, covers
cache-first; stream prefix 256KB->1MB, full-range cache clone removed;
app: cached sorted/playable/artists, home ~48 images, Explore artists
24 circles, Samples preload=none + src only when visible, queue 15 rows,
artist videos 12, pointerdown warm (phone), stream src set before meta
render, single refreshPlayerMeta, upd throttled 400ms, poll 120s no
cache-buster, load error no longer wipes a loaded library.
MORE BUTTON: every More now expands in place showing much more (x4, then
x7, x10... each press) instead of jumping away: Home New releases /
Listen again / Quick picks / Artists / Recommended videos, Explore New /
All songs, Library Your songs, Search songs, Artist songs. Show less
label when expanded (home sections).
Proof: node --check worker + 4 app scripts OK; deploy 200; dispatch SW v9
+ moreSec in served HTML; /api/songs ETag+cache headers live; previously
404 Express 15028/14207 now 206. Cold stream still 0.8-3.7s via VM proxy
(colos vary, prefix cache per-colo) — phone one colo + pointerdown warm +
1MB prefix should be better; his phone is final proof, close/reopen SW v9.
NOT fixed: backfill/dedupe dead (needs transient secrets relaunch),
223 YidMusic-artist songs, 48 dup extras, >20MB 409, Zing artists pending.

## 2026-12-28 late: restart + Zing artists + Zing speed
- Backfill+dedupe restarted detached (forwarder copying Express downward, dedupe deleted 145 dup extras first run). Ingest secret rotated (old was /tmp-only, lost on VM restart) and now in .ingest_secret (0600, workspace) so dedupe/watchdog survive; worker redeployed with new secret, ingest verified.
- Recover run re-ingested vault copies: playable 1738 -> 1837 before dedupe deletions (status fluctuates by colo cache/dedupe).
- Hourly cron yidmusic-auto-update is now watchdog: restarts dedupe if dead, runs auto_update + zing_match, reports if copier dead. Backfill still needs TG api_hash+bot token env after a VM restart (not stored, per owner promise) - watchdog reports that instead of faking.
- Zing artists exported via one-time token endpoint on Zing worker (removed after, verified 401): zing-artists.json = 2597 artists enName/heName/image. zing_match.py matched 814 songs with Zing photo, canonical heName one page per singer; artist_img live in /api/songs (814), app artist cover prefers Zing photo, SW v10.
- Zing speed b132 deployed (bindings/secrets preserved, verified in served code): edge-cache artists 1h/new+albums 5m/artist 1h, single-device D1 check cached 60s/isolate, audio Cache-Control private 1d, next-track warm re-enabled + selectAudio swap, content-visibility tiles/tracks, artist filter debounce, img decoding async. Phone proof still owed (close/reopen Zing for b132 app.js).

## 2026-12-28 YouTube Music full audit additions (SW v11, deployed)
Search suggestions, Top result, Albums tab; Home Your mixes (My/Discover/New Release/Supermix/Replay), Because you listened, Forgotten favorites; Explore Genres & moods grid, Trending videos, New albums, Charts Top artists/videos; Library Albums + sort; Artist Top songs/About/Fans also like; song menu Add to queue/Save to library/Not interested/Don't recommend artist; full Settings page (General appearance light/dark, Playback incl. Don't play music videos, Data saving quality/Wi-Fi only, Downloads & storage smart downloads, Notifications, Privacy & data pause/clear history/search/manage hidden, About/feedback); queue Save as playlist; volume/mute/like keyboard. No KV. Phone proof owed: close/reopen for SW v11.

## 2026-12-28 21:42 EST — new songs not clear/straight (SW v14, deployed)
Owner: why don't I see all new things clearly and straight on the music site?
Root causes: Home put chips + Your mixes + Because you listened + Forgotten
favorites BEFORE New releases (newest buried below the fold); cards showed
only the year, not the date, so new vs old was unclear; /api/songs was
SW stale-while-revalidate + 30s/SWR cache + 120s poll + 90s index refresh,
and per-colo counts fluctuated (1906 vs 1994).
Fix: Home New releases is now the FIRST section, clear rows newest-first
(20, More expands), each row/card shows Today/Yesterday + time or full
date; mixes/forgotten moved below. App polls 30s with no-store fetch;
SW v14 network-first for /api/songs; worker /api/songs no-store; index
background refresh 90s->20s. Newest song then: 2026-12-28 17:01 EST
(Paroh in Mitzrayim, Chaim Green), then 15:47 EST Jewasity songs.
Verified served HTML has new order, SW v14, stream top song 206,
copier/dedupe/supervisor still running. Phone proof: close/reopen once.

## 2026-12-28 21:46 EST — no new visible / many no covers (SW v15, deployed)
Owner: sees no new things at all, many songs have no covers.
Root causes measured live: (1) ALL 1906 songs have a cover URL and sampled
covers return real JPEGs, but /api/cover only PUT into edge cache, never
READ it — every cover hit Telegram, 1.1-2.8s each, so phone rows showed
black squares for seconds = "no covers". (2) Newest song by date was today
17:01 EST (Paroh in Mitzrayim); watch batch copied 0 new — channels posted
nothing newer, and backfill (old weddings/songs) is buried by date sort, so
count rose but Home top never changed = "no new things".
Fix deployed: cover handler reads caches.default first; ingest stamps
added=Date.now() on new items (preserved on update), /api/songs exposes it;
Home "Just added" section FIRST (sorted by added, shows backfill as it
lands) above New releases; first 8 rows eager+fetchpriority; img placeholder
gradient not black; SW v15.
Proof: deploy 200, served SW v15 + Just added in HTML, status ~1894-1994
(colo cache), newest 2026-12-28T22:01Z, copier copying Wedding zip tracks
(2140/2142) + dedupe + supervisor running. Cover cache hit cannot be proven
from VM (proxy hops DEN/EWR/LAX colos, cache is per-colo; phone stays on
one colo). Just-added rows appear after next copier ingest flush (every 50
copies). Phone proof: close/reopen once for SW v15.

## 2026-12-28 late — "do everything missing" pass (SW v17)
- Copier had died again (VM restart, ~11 min); supervisor restarted, verified copying.
- ROOT wedding slowness: zip albums were copied track-by-track but only ingested
  every 50, so a crash/proxy drop lost the whole wedding and it recopied forever.
  Now flush after EVERY zip album, batch threshold 25, wedding batch LIMIT 120.
- Ingest secret literal removed from backfill_all.sh (reads .ingest_secret 0600).
- App: promo/news videos hidden everywhere; "YidMusic" no longer listed as a
  singer; weddings grouped by the real wedding (zip msg) with caption name;
  Just added = singles only (weddings stay separate); artist page works for
  wedding-only singers; Library sort A-Z/Most songs really works; Explore
  Artists More; Settings Restricted mode (wired).
- zing_match: singer named in title (no singer in source) -> that singer's page
  + photo. Ran live: 1028 songs with Zing photo.
- Big-video repair raised to 5/loop. Old crashed tmp zip dirs cleaned.
- Honest: backfill NOT complete (Express/MusicOnTime/Wedding thousands of msgs,
  hours, resumable; supervisor 30s + hourly watchdog restart it). ~273 songs
  still artist "YidMusic" (mostly non-music/no singer in source). Count read
  1894-1971 depending on colo cache while weddings ingest.

## 2026-12-28 23:14 EST — 3 more channels joined by owner, added
Owner joined (join times 23:11-23:13 EST): YnRemix (מוזיקה דתית - איכות יוטיוב
ורמיקסים, head 1092), YnMusicGroup2 (מוזיקה דתית הקבוצה, group, head 28750),
danielrmusic4 (מוזיקה דתית - קליפים, head 1537), YnMusic3 (מוזיקה דתית, head
15613) — 3 channels + their group, all four added as sources (forwarder
SOURCES, build PREVIEW, auto_update CHANNELS, backfill priority batch
LIMIT=400). YnMusic3/YnMusicGroup2 are mirrors; dedupe keeps one copy.
First batch: YnMusic3 100 + YnRemix ~100 ingested, live total 1894->2044,
stream 206 + real cover 200 verified. Full backfill is thousands of songs
(YnMusic3 ~7.8k, group ~14k msgs, clips 1537 videos many >19MB compressed)
— hours, resumable cursors, supervisor+dedupe running.
Fixes in this pass: backfill_all.sh INGEST_SECRET literal was stale (ingest
"no") — now reads .ingest_secret; watch watermarks seeded for new sources
so watch does not copy oldest-first; big AUDIO >19MB now re-encoded 128k
in forwarder + fix_big_videos (was 409 on stream, e.g. YnMusic3/15612).
Worker redeployed with new PREVIEW list, secrets preserved, no KV.

## 2026-12-28 late — refresh stays put + no links/source anywhere (SW v19)
- Refresh: whole place saved on every change (page, tabs, search, artist/
  wedding/list, scroll, queue, song, second, playing, player open, shuffle/
  repeat/rate) in sessionStorage; on load it restores that exact place
  instead of the front page and resumes the song at the same second,
  playing again if it was playing (one tap if the phone blocks autoplay —
  a browser cannot literally keep audio running through a reload).
  Address bar is cleaned to "/" on load.
- No links/source visible anywhere: Share buttons + share()/openSrc removed;
  public song ids are now opaque hashes (real id names the source channel
  and never leaves the worker; saved likes/history/playlists/downloads are
  migrated by the same hash in app.html); covers and artist photos are
  proxied through /api/cover + /api/artist-img (no external image URLs);
  titles/artists/lyrics/wedding captions stripped of URLs, @handles,
  "uploaded by", channel names, "Official Channel"; /api/songs leak scan
  clean (0 channel names, t.me, telegram, http, @); /worker.js.txt removed.
- Proof: headless Chrome on a local mirror with live data — Explore/Weddings
  + player open + song at 0:42 -> reload -> same page/tab, same song
  playing past 0:50; Library/Songs scroll 900 -> reload -> scroll 900,
  music still playing. Live: stream 206, cover/artist-img 200 JPEG,
  lyrics clean, status 2056 songs, SW v19. Phone proof still his:
  close/reopen once, play a song, refresh.

## 2026-12-29 00:08 EST — every place only what belongs (SW v20, deployed)
Owner: at Weddings see only weddings, nothing else; every place holds only
what belongs there. Leaks found+fixed: isWedding used title/text regex, so
8 wedding-TITLED singles (e.g. די חתונה נאכט) sat in Weddings as fake
1-track weddings — now isWedding = real wedding flag only. MusicOnTime zip
albums now flagged wedding too (were singles), grp unique per source.
Songs places (Library Songs, Explore All songs, Charts Top songs, artist
Songs/Top, Search Songs + All's Songs section, genre search) = audio
singles only; New releases/Quick picks/moods/mixes/Because/Forgotten/
Listen again/Just added = playable singles, no weddings/promos; Videos/
Samples/Recommended/Trending = working music videos, no weddings/promos;
Albums = audio singles, real artist; Related/Radio/default queue never
cross the wedding/single line (wedding track queues its own wedding).
Verified live: SW v20, status 2056, /api/songs 2070 rising, wedding tracks
63 in exactly 3 weddings (37/14/12, zero singletons), singles 2007
(1649 audio / 358 video), copier still copying weddings. Phone proof:
close/reopen once for SW v20.

## 2026-12-29 SW v21 — gestures + video issues
Owner video (00:24 EST) + order: fix everything, add every YouTube Music
swipe exactly where it belongs. Done/deployed, GitHub 3dbf35a:
- Player: swipe DOWN to minimize (drag follows finger, chevron tap too),
  swipe cover LEFT/RIGHT = next/previous with slide, double-tap sides
  seek ±10s (video) / double-tap like (song).
- Mini-player: swipe UP open, LEFT/RIGHT next/prev, DOWN dismiss.
- Sheets swipe down to close; left-edge swipe back; long-press any song
  = menu (no browser long-press menu anywhere); queue row swipe-left
  removes; Samples double-tap like.
- Broken song (his "Regaim Achronim" 409) auto-skips to next, remembered
  in ym_bad, never stuck toast; 14s stall watchdog; toast 2.2s.
- Artist parsed from "Title - Artist" (Regaim -> Ohad Cohen); non-music
  videos (no singer/promo) hidden everywhere; Because/Forgotten/Listen
  again only real music (Forgotten = his own older history or hidden).
- Duplicate playlists merged on load; account sheet head unclipped;
  chips fade at edge; cover cache ?v=5.
- Gesture test in headless Chrome w/ live data: all 10 checks true
  (swipe next/prev/minimize/mini-up/mini-next/sheet-close/long-press/
  broken-auto-skip). Screenshot live-shots5/home-v21.png.
- Copier had died again (VM restart/proxy) — supervisor restarted
  05:30 UTC, copying weddings. Songs 2070 at deploy.

## 2026-12-29 — sign-in gate + sign up + Google + admin settings/stats (SW v22)
Owner: add admin settings, sign in, sign up, Google sign in; WITHOUT sign-in
cannot enter at all; admin sees who is online now, how many signed up, all stats.
- Gate: unauthenticated / = sign-in page only (Sign in / Create account /
  Continue with Google, YT-Music look); every /api/* except auth + status
  (counts only, watchdog) = 401. Stream/cover/songs all gated. Internal
  copier/dedupe/zing scripts pass x-secret and keep working (headers added).
- Accounts NO KV/NO D1: users + admin settings in a special __auth__ entry
  inside the same pinned Telegram-vault index (ingest preserves it, songs API
  filters it). Passwords PBKDF2-100k hashed. Session = HMAC cookie, 180 days.
  First account = admin; owner emails (yeshiva315/avrumy5872877/avrumy500
  @gmail.com) are admin on sign-up. Library (liked/playlists/history/settings)
  syncs to the account.
- Admin settings (account menu + Settings, admin only): online now list
  (30s heartbeat, online = seen <2 min; presence in worker memory+Cache API
  per colo — VM proxy hops colos so it flickers in tests, phone stays one
  colo), sign-ups total/today/week/month/Google/admins, music stats
  (songs/artists/videos/weddings/tracks/audio), allow-sign-ups toggle,
  close-YidMusic (maintenance, admin only enters) toggle, people list with
  online dot/joined/last-in + make/remove admin, close/open, delete account.
- Google sign-in: full OAuth flow built (/api/auth/google + callback,
  creates/links account by email, photo/name). NOT live yet: needs
  GOOGLE_CLIENT_ID + GOOGLE_CLIENT_SECRET worker secrets and Google console
  redirect URIs https://yidmusic.dispatch-avrumy500.workers.dev/api/auth/google/callback
  and https://yidmusic.yeshiva315.workers.dev/api/auth/google/callback
  (yeshiva315 proxies dispatch, so callback lands on dispatch). Until then
  the Google button says "not set up yet" — do not claim Google works.
- Proof live: unauth / = sign-in page, songs/stream 401; test sign-up ->
  admin, me/songs/presence/admin-stats OK (2070 songs, stats correct),
  wrong password rejected, right password sign-in OK, sign-out re-gates.
  Test account test@yidmusic.test "Test (delete me)" was DISABLED after
  proof; owner (admin on sign-up) can delete it in Admin settings > People.
  Cross-colo note: a brand-new session can 401 for a few seconds on a stale
  colo; currentUser force-refreshes the pinned index once on user-not-found.
  Copier/dedupe/supervisor kept running through deploy (weddings copying).

## 2026-12-29 — site froze, could not scroll (SW v23, deployed)
Owner: almost whole site freezes terrible, cannot scroll to see everything
down/up. Root causes: infinite-scroll handler rebuilt the WHOLE view
innerHTML near the bottom with moreOpen multiplying every section
(24->96->168+ cards/rows, all covers re-decoded), and that huge moreOpen
was saved/restored on refresh; /api/songs 742KB re-downloaded no-store
every 30s, all 2070 re-cleaned/re-sorted (Date.parse per comparison)
before the unchanged check; byId linear scans; albums()/weddings()
recomputed per render/keystroke; search re-normalized every song per
keystroke; artist/album imgs not lazy; video probing (80 warm fetches)
re-ran every Home render; overflow-x:hidden + scroll-snap shelves fought
vertical scroll; long-press could fire mid-scroll.
Fix (patch_perf.py): scrolling APPENDS 20 rows at bottom, never rebuilds;
More capped (one page, max 96); expanded state not restored; smaller
first paint (home 26 rows/29 cards/819 DOM); per-song _ts/_nn/_na/_nx/_fmt
precomputed; byId Map; albums/weddings/singles caches; search debounce
160ms; lazy imgs; video list probed once/session (40 candidates);
overflow-x:clip, no snap shelves, no permanent will-change; songs ETag
revalidation (private,no-cache; conditional = 304 0B verified live),
poll 60s, unchanged poll = 0ms no-op; saveState throttled 2.5s.
Proof headless Chrome, local mirror, live 2070 songs, 390px: home/
explore/library render 7ms, 6 bottom-scrolls appended 20 rows each
(page grew, place kept), scroll back to top y=0, search 7ms.
Deployed dispatch (yeshiva315 proxy), SW v23 live, status 2070,
stream 206, copier/dedupe/supervisor still running. Phone proof his:
close/reopen once for SW v23, scroll down/up.

## 2026-12-29 — real numbers everywhere + only one admin (SW v24, deployed)
Owner: real numbers for every thing; only avrumy5872877@gmail.com is the
admin; at Weddings show how many WEDDINGS, not each track as a wedding;
same for albums and everything.
- One canonical count definition, client and server identical (server
  counts from exactly what /api/songs sends, album year in
  America/New_York, so phone and Admin agree): songs = audio singles,
  videos = music-video singles (real singer, not promo), otherVideos =
  hidden non-music videos, weddings = distinct wedding groups (zip
  group, else singer+day), weddingTracks = tracks inside them, albums =
  distinct album groups shown (singer+year, >=3 songs), artists = real
  singers ("YidMusic" placeholder excluded). Disjoint: songs + videos +
  otherVideos + weddingTracks = total.
- Live at deploy: total 2070 = songs 1649 + music videos 196 + other
  videos 162 + wedding tracks 63; weddings 3, albums 119, artists 1155.
  Before: status/admin said "songs 2070, artists 1136" (everything
  counted as songs, placeholder counted as a singer, no albums count).
- Every visible number fixed: Home/Explore/Library/Search section
  counts, artist cards/pages (songs/videos/weddings/albums separately,
  never folded into "songs"), Library header + About (counts line),
  playlists/liked/downloads/history (only items really here), queue
  (tracks), mood cards, Admin tiles (Songs/Music videos/Weddings/
  Albums/Artists/Wedding tracks/Other videos/Everything).
  /api/status and /api/refresh now return the real breakdown (songs is
  real songs; total/playable is everything). /api/artists count = his
  songs, with videos/weddings/weddingTracks/total separate.
- Admin: ADMIN_EMAIL=avrumy5872877@gmail.com only. Role is derived from
  the email on every request (pubUser/currentUser/admin endpoints/
  maintenance), stored roles are normalized on every auth save, first
  account and the other owner emails (yeshiva315/avrumy500) no longer
  grant admin, make/remove-admin is gone from the UI and refused by the
  server ("Only avrumy5872877@gmail.com is admin"). The disabled test
  account is therefore no longer admin. He can sign up even if new
  sign-ups are closed. Admins stat can only ever be 0 or 1.
- Proof: worker + 5 app scripts node --check clean; deploy 200,
  secrets preserved (bot/vault true, kv:false); both URLs status agree
  on the breakdown above; SW v24 live; unauth /api/songs and
  /api/admin/stats 401; served app has counts helpers, no "Make admin";
  dedupe run_once clean (2070 items, 0 dup groups); copier/dedupe/
  supervisor still running, weddings still copying. Phone proof his:
  close/reopen once for SW v24, sign in with avrumy5872877@gmail.com
  (Admin settings appears; any other email gets no Admin).

## 2026-12-29 — player/video issues + slow upload + Artists place (SW v26)
Owner video 00:58 EST: many songs "Couldn't play", player 0:00/0:00, not
like YouTube Music, "YidMusic" as title/singer, note-only covers with text
overlapping, Samples old/non-music, history counted unplayed songs, test
account in Admin. Then: why is music upload terrible slow; small x close;
proper Artists place with all artists; Google sign-in.
ROOT CAUSE broken songs (measured: 32/40 random streams 409): zing_match.py
(hourly watchdog) fetched /api/songs (opaque token ids) and ingested updates
under the TOKEN as id, creating 1,140 phantom index entries with no file_id
that shadowed the real songs in findSong. Fix: findSong prefers the real
playable entry; ingest rejects token-pattern ids; one-time cleanup merged
phantom artist/photo info into real entries and deleted 1,140 phantoms
(index 3731 -> 2591); zing_match/dedupe/forwarder now use rid (real id,
x-secret only). After: 30/40 random streams 206, top songs all 206.
Remaining 409s: file too big (>20MB Bot API getFile limit) and wrong
file_id (old recover.py packed ids). repair_broken.py recaptures wrong
file_ids via Bot API copyMessage in the vault (fast, no MTProto session);
fix_big_videos.py now finds songs by our_msg via /api/index-meta (wedding
zip tracks included, were skipped forever), 3 repairs at once, FIX_LIMIT=10.
Wedding tracks were also being deduped away (every wedding has "01 Chupa"):
ingest + forwarder + dedupe now never dedupe wedding/zip/generic titles.
SLOW UPLOAD root causes: one track at a time (zip download ~150MB through
proxy, then 13 sequential uploads), same album cover uploaded per track,
existing-id check compared real ids to opaque tokens (never matched ->
recopying), a redundant full all-sources pass every loop, dedupe deletes
sent token ids that never matched. Fix: 4 zip tracks upload at once
(part_size 512KB), one cover upload per album reused, rid existing check,
loop = watch -> weddings -> new channels -> singles (no overlap pass),
dedupe guards non-list + wedding exempt + rid deletes.
Player like YouTube Music: Song/Video toggle in the head, cover smaller
(min(100%-32px,340px,40dvh)) so title/artist/actions/seek/controls/tabs
fit one screen, order cover->title->artist->Like/Dislike/Comments/Save/
Download/Radio->seek->controls->UP NEXT/LYRICS/RELATED, small x close in
player head and mini-player. Duration shows on loadedmetadata (throttle
was hiding it), broken song retries once fresh before skipping, history
only when a song really plays. No "YidMusic" title/singer (derived or
Unknown artist, excluded from artist counts). Generated covers have NO
text printed on them; singer photo is the cover fallback. Samples: music
videos from 2023+ only. Test account purged from Admin on auth save.
Artists place: Explore>Artists and Library>Artists = every artist
(1,156) in one place, search artists, sort Most songs/A-Z/Following,
60 at a time with More (past the old 96 cap), follow button per row.
Google sign-in: /api/auth/google-idtoken added (ID-token verify, aud
check) so only GOOGLE_CLIENT_ID is needed on the worker, no secret.
STILL NOT LIVE: no Google client ID exists yet — parent/owner browser
step: Google console OAuth client (Web) with redirect URIs
https://yidmusic.dispatch-avrumy500.workers.dev/api/auth/google/callback
and https://yidmusic.yeshiva315.workers.dev/api/auth/google/callback,
then set GOOGLE_CLIENT_ID (+SECRET for the redirect flow) on the worker.
Until then the Google button says not set up; email sign-in works, only
avrumy5872877@gmail.com is admin. Do not claim Google works.
Proof: worker + 5 app scripts node --check clean, deploy 200 secrets kept,
SW v26 live, served HTML has artistsPlace/smallx, status 2083 songs /
1156 artists / kv:false, copier+dedupe+supervisor running (one orphan
forwarder from the restart was killed; single session again).
Phone proof his: close/reopen once for SW v26.
Repair scan 2026-12-29: 2081 vault copies checked, ok 1737, wrong file_id
18 (all 18 recaptured via forwardMessage + delete copy), too big 326
(fix_big_videos, now FIX_LIMIT=20/loop, 3 at once, by our_msg).
Prefix-cache key bug: fill used real id, stream looked up token id, so the
1MB fast-start prefix never hit; both use tok(id) now (SW v29). App warms
top 6 new singles staggered on load; pointerdown warm + next-song warm stay.
Copying faster safely: messages collected per source, copied in chunks of
24 with upload semaphore 4 + download semaphore 3 (same single MTProto
session, no parallel sessions), ffmpeg compress in a thread (was blocking
the event loop), flush after each chunk with ingest retries (one transient
worker 1101 no longer loses a whole wedding batch/cursor).
Broken-hidden 2026-12-29 (SW v30): tracks whose vault file is >20MB (Bot
API cannot serve them) are hidden from the public list/counts until
fix_big_videos compresses them (ingest clears broken + sets real size);
internal x-secret list still sees them so nothing recopies. Visible
total dropped 2105 -> 1778, all playable; videos 196 -> 30 until the
big ones are compressed (20/loop). Honest numbers over fake playable.

## 2026-12-29 02:06 EST — owner added channels, found + added all
Join dates (GetParticipantRequest): Yiddishcarmusic (שטייטע קאר Music,
head 155) joined 01:52 EST, Yiddish_Music group (אידישע מוזיק, head 4934)
joined 01:54 EST — the two new ones. Both added as sources (forwarder
SOURCES, build PREVIEW, auto_update CHANNELS, backfill new-channels batch);
watch watermarks seeded, backfill newest-downward. Worker rebuilt+deployed
dispatch (secrets kept, no KV); also fixed PREVIEW merged entry
"YiddisheMusic|danielrmusic4" -> danielrmusic4. First batch: Yiddishcarmusic
fully copied (155 down to 1, 64 songs in), Yiddish_Music copying downward
from 4934 (sparse music in group, thousands of messages, resumable).
Live: total 1778 -> 1846 visible, songs 1525 -> 1592, artists 1003 -> 1054;
69 new-source songs in fresh-colo list, stream sample 206 audio/mpeg.
Copier/dedupe/supervisor restarted and running; new posts from both
auto-upload via watch batch. Backfill of the group NOT complete yet.
Note: Yiddish_Music_Playlist/Lyrics/Videos/YiddisheMusic/linkstogo show
UserNotParticipantError (not in dialogs) — already-copied music stays.

## 2026-12-29 — New Albums Drive import (owner order)
Owner: take the first Drive link (New Albums, all albums folder) and put all
that music up. Folder "New Albums 3.0 Drive": 74 albums, 735 MP3 tracks,
7.5GB, 22 booklet PDFs (not uploaded — music only). drive_import.py runs in
backfill_all.sh after the watch batch (same single MTProto session, never
parallel): downloads via the connected Drive connector, uploads into the
Vault with ID3 title/artist/album + cover, >19MB audio compressed, ingests
with album field; newest albums first, resumable via drive_state.json,
inventory cached 6h so new albums in that Drive flow in by themselves.
No Drive link/source exposed anywhere. Albums now group by real album name
(app + server counts, SW v31); album tracks are exempt from dedupe so a
whole album stays whole. First batch proof: 24 tracks ingested, stream 206
audio/mpeg, cover 200 JPEG, status total 1846 -> 1870, albums 105 -> 108.
Full 735 not yet in at report time — copying continues every loop.


## 2026-12-29 — Google sign-in secrets set live
Downloaded OAuth client JSON (project shorts-e05cc, both workers.dev
redirect URIs + origins registered) -> GOOGLE_CLIENT_ID +
GOOGLE_CLIENT_SECRET set as worker secret_text bindings via Cloudflare
secrets API (values never printed/committed). Live proof: /api/auth/me
google:true on both hosts; /api/auth/google 302 to
accounts.google.com with client_id matching the JSON and registered
dispatch callback + state cookie; bogus ID token -> 401 (configured,
not 503). deploy.py now includes the Google names and keep_bindings
unless all 5 secrets are passed, so a redeploy cannot wipe them.
NOT yet proven: a real owner Google account completing sign-in on his
phone/browser. If the consent screen is still in Testing, only listed
test users can sign in; publishing the app (Google Auth Platform >
Audience > Publish app, browser step) is needed for everyone — scopes
are only openid/email/profile.

## 2026-12-29 — Albums place (owner approved pictures, SW v32)
Owner: no place where albums go — make a place to see all albums.
Picture-first approved, then built exactly as pictured: Explore has a
clear Albums section with real count + See all (and an Albums chip);
Library Albums opens the same full Albums place; desktop sidebar has
Albums (Home/Explore/Library/Albums/Samples), phone bottom bar unchanged
(Home/Samples/Explore/Library). Albums page: back + Albums, real count,
Search albums, Recent/A-Z/Most songs, 2-column phone grid / 5-column
desktop grid scrolling down through ALL albums, appending 30 at a time
in place (never rebuilds/freezes), More albums button as fallback.
Every existing album grouping stays visible: real named albums plus the
singer+year groupings that already make up the album count; only audio
singles with a real singer — weddings stay in Weddings, videos/non-music
never mix in. Tap an album: cover, name, Album • singer • N songs,
Play/Shuffle, tracks numbered in album order. No source link anywhere.
Proof (headless, live data, phone 412px + desktop 1440px): status
albums=114 and page count 114, appended cards 114 unique, search GUTS
1 album/10 songs, all three sorts, GUTS tracks in pictured order,
Play starts (t>0, readyState 4), Shuffle changes order and plays,
Library Albums and desktop sidebar Albums open the same place.
Both hosts serve the identical build, SW v32, google:true preserved.
Phone proof still owed: close/reopen once.
