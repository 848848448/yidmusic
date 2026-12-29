#!/bin/bash
cd "$(dirname "$0")"
exec 9>.copier.lock
flock -n 9 || { echo "copier already running"; exit 0; }
export CHANNEL_ID="-100""5677""505034"
source .copier_env
while true; do
  echo "=== watch batch $(date -Is) ===" >> backfill.log
  MODE=watch LIMIT=200 .venv/bin/python forwarder.py >> backfill.log 2>&1 9>&-
  echo "=== drive albums batch $(date -Is) ===" >> backfill.log
  DRIVE_LIMIT=96 .venv/bin/python drive_import.py >> backfill.log 2>&1 9>&-
  echo "=== weddings batch $(date -Is) ===" >> backfill.log
  SOURCES="Weddingst""odownload","Music""OnTime" LIMIT=500 .venv/bin/python forwarder.py >> backfill.log 2>&1 9>&-
  echo "=== new channels batch $(date -Is) ===" >> backfill.log
  SOURCES="YnMu""sic3","YnMusi""cGroup2","YnR""emix","daniel""rmusic4","Yiddish""carmusic","Yiddis""h_Music" LIMIT=2000 .venv/bin/python forwarder.py >> backfill.log 2>&1 9>&-
  echo "=== singles batch $(date -Is) ===" >> backfill.log
  SOURCES="ExpressM""usicDrops","Jewasi""tyMusic","Yiddish_Mus""ic_Playlist","Yiddish_Mu""sic_Lyrics","Yiddish_Mu""sic_Videos","Yiddis""heMusic" LIMIT=2000 .venv/bin/python forwarder.py >> backfill.log 2>&1 9>&-
  echo "=== fix big videos $(date -Is) ===" >> backfill.log
  FIX_LIMIT=60 .venv/bin/python fix_big_videos.py >> backfill.log 2>&1 9>&-
  sleep 5
done
