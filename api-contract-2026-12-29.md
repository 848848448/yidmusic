# YidMusic API contract for the app (2026-12-29 server audit)

Hosts (same worker, both live): https://yidmusic.yeshiva315.workers.dev and
https://yidmusic.dispatch-avrumy500.workers.dev

## Auth
- Sign in/up: POST /api/auth/signin|signup {email,password[,name]} -> Set-Cookie ym_session (180d, HttpOnly).
- EVERY other /api/* call needs that cookie, including /api/cover/*, /api/artist-img/*,
  /api/stream/*, /api/warm/*. Send it on the image loader and on ExoPlayer requests too,
  or covers are grey (401 JSON) and playback skips.
- 401 = sign in again. 409 on stream = that item is not playable yet, skip only that item.

## Counts (never recount from raw fields)
- GET /api/status -> {total,songs,videos,otherVideos,weddings,weddingTracks,albums,artists}
  songs=audio singles, videos=real music videos, weddings=distinct wedding groups,
  albums=distinct shown album groups, artists=distinct canonical singers.
- Or use the lengths of /api/albums, /api/weddings, /api/artists. They agree with /api/status.

## Albums
- GET /api/albums -> [{key,name,artist,year,day,real,count,cover,song_ids}]
  Definition: real named albums (any size) + singer+year groups of >=3 audio singles
  with a real singer. Weddings/videos never included.
- Per song: album_key/album_name = its shown album group or null. album = real named
  album only, null for most singles: NEVER display album, NEVER group by (artist,album)
  (that was the 984 albums titled "null" bug; correct count is 215).
- Album title to show: album_name (never null when album_key is set), else /api/albums name.

## Weddings / artists
- GET /api/weddings -> [{key,name,artist,day,count,cover,song_ids}]
- Per song: is_wedding (bool), wedding_key, wedding_name. w=1 is the legacy flag.
- GET /api/artists -> [{name,count,songsCount,videos,weddings,weddingTracks,total,artist_img,cover,songs}]
  name is canonical (one singer = one name). artist_img is that singer's photo or null.

## Catalog
- GET /api/songs?slim=1 for the app (no text). Fields: id,title,artist,artists,
  artist_img,album,album_key,album_name,is_wedding,wedding_key,wedding_name,w,grp,
  kind ("audio"|"video"),date,added,duration,cover.
- title/artist/artists are already cleaned + canonical; display as-is, do not re-parse.
- duration = seconds or null (null for ~70%: use the player's own duration, show --:--).
- ETag/If-None-Match supported (304). Gzip: send Accept-Encoding: gzip (OkHttp default).
- grp = opaque zip-group token or null. IDs are opaque tokens; never parse them.

## Covers
- Use the cover field verbatim (includes ?v=9 cache-buster). Always raster JPEG/PNG,
  never SVG. cover_kind says what served: own|album|wedding|artist|related|placeholder.
  Resolution: own cover, then same-album, same-wedding, singer photo (from any of
  that singer's songs), same-singer cover, neutral placeholder last. Albums,
  weddings and artists endpoints carry cover + cover_kind too; artist_img is
  backfilled from any song carrying that singer's photo.
- artist_img = singer photo endpoint or null; it is NOT the song/album cover.
- Ignore embedded file artwork; the cover field is the correct cover.
- Covers are immutable-cached 7 days (placeholder 1 hour); do not strip the query string.

## Stream
- GET /api/stream/<id> with cookie + Range. 200/206, Accept-Ranges: bytes,
  Content-Range/Content-Length correct, audio/mpeg or video/mp4 by kind.
- POST/GET /api/warm/<id> pre-warms the first 1MB (204 ok, 409 not playable).
