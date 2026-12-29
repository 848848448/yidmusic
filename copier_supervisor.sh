#!/bin/bash
# YidMusic copier supervisor: keeps backfill_all.sh (copier) + dedupe_bot.py
# alive, kills a hung copier, writes a heartbeat, rotates logs, and backs
# off exponentially if the copier crashes repeatedly soon after starting.
# Started by yidmusic_watchdog.sh (hourly cron) or by hand. Single instance
# via flock. Never prints or reads secret values.
#
# Tunables (env, all optional):
#   YIDMUSIC_DIR        dir to run in (default: this script's dir)
#   LOOP_SECS           supervisor loop sleep            (default 30)
#   HUNG_SECS           backfill.log silence = hung      (default 720 = 12m)
#   FAST_CRASH_SECS     copier runtime below this = fast crash (default 180)
#   BACKOFF_BASE_SECS   first backoff delay              (default 30)
#   BACKOFF_MAX_SECS    backoff delay cap                (default 900)
#   BACKFILL_LOG_MAX    backfill.log size cap in bytes   (default 20971520)
#   OTHER_LOG_MAX       supervisor/dedupe log cap bytes  (default 5242880)
#   LOG_KEEP            rotated copies to keep           (default 3)
#   *_PATTERN           pgrep/pkill -f patterns (tests scope these to a
#                       sandbox dir so a test supervisor can never see or
#                       kill the live copier)
DIR="${YIDMUSIC_DIR:-$(cd "$(dirname "$0")" && pwd)}"
cd "$DIR" || exit 1

LOOP_SECS="${LOOP_SECS:-30}"
HUNG_SECS="${HUNG_SECS:-1800}"
FAST_CRASH_SECS="${FAST_CRASH_SECS:-180}"
BACKOFF_BASE_SECS="${BACKOFF_BASE_SECS:-30}"
BACKOFF_MAX_SECS="${BACKOFF_MAX_SECS:-900}"
BACKFILL_LOG_MAX="${BACKFILL_LOG_MAX:-20971520}"
OTHER_LOG_MAX="${OTHER_LOG_MAX:-5242880}"
LOG_KEEP="${LOG_KEEP:-3}"
COPIER_PATTERN="${COPIER_PATTERN:-[b]ackfill_all\.sh}"
DEDUPE_PATTERN="${DEDUPE_PATTERN:-[d]edupe_bot\.py}"
FORWARDER_PATTERN="${FORWARDER_PATTERN:-[f]orwarder\.py}"
DRIVE_PATTERN="${DRIVE_PATTERN:-[d]rive_import\.py}"
FIXBIG_PATTERN="${FIXBIG_PATTERN:-[f]ix_big_videos\.py}"
HEARTBEAT="${HEARTBEAT:-$DIR/.supervisor_heartbeat}"

exec 8>.supervisor.lock
flock -n 8 || exit 0

log() { echo "supervisor $* $(date -Is)" >> supervisor.log; }

# Copy-truncate rotation: children append with >> (O_APPEND), so truncating
# in place keeps their fd valid and writing to the fresh file. Renaming
# would strand them writing to the rotated copy. A few lines written
# between the copy and the truncate can be lost; acceptable for a log.
rotate_if_big() {
  local file="$1" max="$2" size i
  [ -f "$file" ] || return 0
  size=$(stat -c %s "$file" 2>/dev/null || echo 0)
  [ "$size" -gt "$max" ] || return 0
  i=$LOG_KEEP
  while [ "$i" -gt 1 ]; do
    [ -f "$file.$((i-1))" ] && mv -f "$file.$((i-1))" "$file.$i"
    i=$((i-1))
  done
  cp -f "$file" "$file.1" 2>/dev/null
  : > "$file"
  log "rotated $file (${size} bytes, kept $LOG_KEEP)"
}

current_batch=""
crash_streak=0
copier_started_at=0       # epoch we last started (or first saw) the copier
copier_started_by_us=0    # 0 = adopted already-running copier, runtime unknown
next_restart_at=0         # backoff: do not restart copier before this epoch
suppress_backoff=0        # set after a hung-kill: restart at once, no streak
state="starting"

write_heartbeat() {
  local now batch copier_pid dedupe_pid log_mtime log_bytes tmp
  now=$(date +%s)
  batch=$(tail -c 1048576 backfill.log 2>/dev/null | grep '^=== ' | tail -n 1 | sed 's/^=== //; s/ ===$//')
  [ -n "$batch" ] && current_batch="$batch"
  copier_pid=$(pgrep -f "$COPIER_PATTERN" 2>/dev/null | head -n 1)
  dedupe_pid=$(pgrep -f "$DEDUPE_PATTERN" 2>/dev/null | head -n 1)
  log_mtime=$(stat -c %Y backfill.log 2>/dev/null || echo 0)
  log_bytes=$(stat -c %s backfill.log 2>/dev/null || echo 0)
  tmp="$HEARTBEAT.tmp.$$"
  {
    echo "timestamp=$(date -Is)"
    echo "epoch=$now"
    echo "supervisor_pid=$$"
    echo "state=$state"
    echo "current_batch=$current_batch"
    echo "copier_pid=${copier_pid:-}"
    echo "dedupe_pid=${dedupe_pid:-}"
    echo "backfill_log_mtime=$log_mtime"
    echo "backfill_log_age_secs=$((now - log_mtime))"
    echo "backfill_log_bytes=$log_bytes"
    echo "crash_streak=$crash_streak"
    echo "next_restart_at=$next_restart_at"
  } > "$tmp" && mv -f "$tmp" "$HEARTBEAT"
}

start_copier() {
  log "restart copier"
  setsid nohup "$DIR/backfill_all.sh" >> backfill.log 2>&1 < /dev/null 8>&- &
  copier_started_at=$(date +%s)
  copier_started_by_us=1
  next_restart_at=0
  suppress_backoff=0
  state="running"
}

trap 'state=stopped; write_heartbeat; exit 0' TERM INT

log "started pid=$$ loop=${LOOP_SECS}s hung=${HUNG_SECS}s"

while true; do
  now=$(date +%s)
  if [ -f .copier_pause ]; then
    state="paused"
  elif pgrep -f "$COPIER_PATTERN" >/dev/null || pgrep -f "$FORWARDER_PATTERN" >/dev/null || pgrep -f "$DRIVE_PATTERN" >/dev/null || pgrep -f "$FIXBIG_PATTERN" >/dev/null; then
    # Orphaned child holding the copier lock is still copying alone:
    # never start a second loop/session, never count it as a crash.
    state="running"
    if [ "$copier_started_at" -eq 0 ]; then
      copier_started_at=$now   # adopted a copier we did not start
      copier_started_by_us=0
    fi
    # Hung copier: process exists but backfill.log silent too long.
    # Checked BEFORE log rotation, because rotation refreshes the mtime
    # and would otherwise mask the silence for another HUNG_SECS.
    mt=$(stat -c %Y backfill.log 2>/dev/null || echo "$now")
    if [ $((now - mt)) -gt "$HUNG_SECS" ]; then
      log "kill hung copier (log silent $((now - mt))s, batch: $current_batch)"
      # Children first (they hold the single media session), then the
      # backfill shell, then KILL anything that ignored TERM.
      pkill -f "$FORWARDER_PATTERN" 2>/dev/null
      pkill -f "$DRIVE_PATTERN" 2>/dev/null
      pkill -f "$FIXBIG_PATTERN" 2>/dev/null
      pkill -f 'hatch_gws_cli drive files get' 2>/dev/null
      sleep 3
      pkill -f "$COPIER_PATTERN" 2>/dev/null
      sleep 2
      pkill -9 -f "$FORWARDER_PATTERN" 2>/dev/null
      pkill -9 -f "$DRIVE_PATTERN" 2>/dev/null
      pkill -9 -f "$FIXBIG_PATTERN" 2>/dev/null
      pkill -9 -f "$COPIER_PATTERN" 2>/dev/null
      copier_started_at=0
      suppress_backoff=1
      start_copier   # hung-kill restarts at once, no backoff
    fi
  else
    # Copier absent. Work out backoff from how long the last run lasted.
    if [ "$copier_started_at" -ne 0 ]; then
      runtime=$((now - copier_started_at))
      if [ "$suppress_backoff" -eq 1 ]; then
        suppress_backoff=0
        next_restart_at=0
      elif [ "$copier_started_by_us" -eq 1 ] && [ "$runtime" -lt "$FAST_CRASH_SECS" ]; then
        crash_streak=$((crash_streak + 1))
        if [ "$crash_streak" -ge 2 ]; then
          delay=$((BACKOFF_BASE_SECS << (crash_streak - 2)))
          [ "$delay" -gt "$BACKOFF_MAX_SECS" ] && delay=$BACKOFF_MAX_SECS
          next_restart_at=$((now + delay))
          log "copier fast-crash #$crash_streak (ran ${runtime}s), backing off ${delay}s"
        else
          log "copier fast-crash #1 (ran ${runtime}s), restarting at once"
        fi
      elif [ "$runtime" -ge 600 ]; then
        crash_streak=0
        next_restart_at=0
      fi
      copier_started_at=0
    fi
    if [ "$now" -ge "$next_restart_at" ]; then
      start_copier
    else
      state="backoff"
    fi
  fi

  if [ -f .dedupe_pause ]; then
    : # dedupe deletions paused by owner/audit; do not restart it
  elif ! pgrep -f "$DEDUPE_PATTERN" >/dev/null; then
    log "restart dedupe"
    setsid nohup python3 "$DIR/dedupe_bot.py" >> dedupe.log 2>&1 < /dev/null 8>&- &
  fi

  rotate_if_big backfill.log "$BACKFILL_LOG_MAX"
  rotate_if_big supervisor.log "$OTHER_LOG_MAX"
  rotate_if_big dedupe.log "$OTHER_LOG_MAX"

  write_heartbeat
  sleep "$LOOP_SECS"
done
