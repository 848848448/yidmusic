# YidMusic

YidMusic is a kosher Jewish music platform: a fast, simple place to listen
to Jewish music — singles, albums, and wedding recordings — organized by
singer, with search, liked songs, playlists, and listening history.

## What it does

- Browse and search the music library by singer, album, and wedding.
- Play audio and music videos in a clean player with queue and shuffle.
- Like songs, build playlists, and pick up listening history across devices.
- New music is added to the library automatically and appears on the site
  without a manual release.
- Sign-in with email or Google; the library is available to signed-in users.

## How it is built

- `app.html` — the web app (single page, no build step for the front end).
- `build.py` — builds `worker.js` from `app.html` and the embedded seed
  catalog, so a fresh deploy works immediately.
- `worker.js` — the server: serves the app, the songs/artists/albums APIs,
  streaming and cover proxies, sign-in, and the admin views. The song index
  is kept in media storage and cached at the edge for fast responses.
- Library tools (`forwarder.py`, `drive_import.py`, `fix_meta.py`,
  `fix_big_videos.py`, `repair_broken.py`, `dedupe_bot.py`,
  `auto_update.py`, `refresh_seed.py`, `recover.py`, `zing_match.py`,
  `audit_live.py`) keep the catalog complete, deduplicated, and playable:
  proper titles, artists, covers, albums, and weddings, with real counts.
- `copier_supervisor.sh` / `yidmusic_watchdog.sh` keep the library tools
  running and restart them if they stop.
- `deploy.py` / `deploy_new.py` deploy the worker.

## Configuration

Secrets and account-specific values are provided through environment
variables / worker secret bindings at deploy time and are never committed:
media storage credentials, the ingest secret, and Google sign-in client
credentials. Local state files, session files, and logs are git-ignored.
