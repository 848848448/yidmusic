#!/bin/bash
cd ~/workspace/yidmusic
exec 8>.supervisor.lock
flock -n 8 || exit 0
while true; do
  if [ ! -f .copier_pause ]; then
    # hung copier: log silent >12 min while process exists -> kill, restart below
    if pgrep -f '[b]ackfill_all.sh' >/dev/null; then
      now=$(date +%s); mt=$(stat -c %Y backfill.log 2>/dev/null || echo $now)
      if [ $((now-mt)) -gt 720 ]; then
        echo "supervisor kill hung copier $(date -Is)" >> supervisor.log
        pkill -f '[f]orwarder.py'; pkill -f '[f]ix_big_videos.py'; pkill -f '[b]ackfill_all.sh'; sleep 3
      fi
    fi
    pgrep -f '[b]ackfill_all.sh' >/dev/null || { echo "supervisor restart copier $(date -Is)" >> supervisor.log; setsid nohup ./backfill_all.sh >> backfill.log 2>&1 < /dev/null 8>&- & }
  fi
  pgrep -f '[d]edupe_bot.py' >/dev/null || { echo "supervisor restart dedupe $(date -Is)" >> supervisor.log; setsid nohup python3 dedupe_bot.py >> dedupe.log 2>&1 < /dev/null 8>&- & }
  sleep 30
done
