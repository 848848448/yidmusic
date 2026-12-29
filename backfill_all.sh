#!/bin/bash
cd ~/workspace/yidmusic
exec 9>.copier.lock
flock -n 9 || { echo "copier already running"; exit 0; }
export CHANNEL_ID=-1005677505034
export INGEST_SECRET=$(cat .ingest_secret)
source .copier_env
while true; do
  echo "=== watch batch $(date -Is) ===" >> backfill.log
  MODE=watch LIMIT=200 .venv/bin/python forwarder.py >> backfill.log 2>&1 9>&-
  echo "=== drive albums batch $(date -Is) ===" >> backfill.log
  DRIVE_LIMIT=120 .venv/bin/python drive_import.py >> backfill.log 2>&1 9>&-
  echo "=== weddings batch $(date -Is) ===" >> backfill.log
  SOURCES=Weddingstodownload,MusicOnTime LIMIT=120 .venv/bin/python forwarder.py >> backfill.log 2>&1 9>&-
  echo "=== new channels batch $(date -Is) ===" >> backfill.log
  SOURCES=YnMusic3,YnMusicGroup2,YnRemix,danielrmusic4,Yiddishcarmusic,Yiddish_Music LIMIT=400 .venv/bin/python forwarder.py >> backfill.log 2>&1 9>&-
  echo "=== singles batch $(date -Is) ===" >> backfill.log
  SOURCES=ExpressMusicDrops,JewasityMusic,Yiddish_Music_Playlist,Yiddish_Music_Lyrics,Yiddish_Music_Videos,YiddisheMusic LIMIT=400 .venv/bin/python forwarder.py >> backfill.log 2>&1 9>&-
  echo "=== fix big videos $(date -Is) ===" >> backfill.log
  FIX_LIMIT=20 .venv/bin/python fix_big_videos.py >> backfill.log 2>&1 9>&-
  sleep 5
done
