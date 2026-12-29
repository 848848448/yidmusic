#!/bin/bash
# YidMusic watchdog: start copier_supervisor.sh if it is absent (or hung).
# Meant for the hourly cron (yidmusic-auto-update) so the copier comes back
# by itself after a VM/service restart kills every process. The supervisor
# then restarts the copier + dedupe within its loop; this script only has
# to revive the supervisor. Safe to run any time: flock + pgrep make a
# second run a no-op while the supervisor is alive.
#
# Usage: yidmusic_watchdog.sh [--check|--dry-run]
#   --check / --dry-run: report status, start and kill nothing.
# Exit: 0 = supervisor running (or check done), 1 = could not start it.
#
# Tunables (env, optional): YIDMUSIC_DIR, SUPERVISOR_PATTERN, HEARTBEAT,
# HEARTBEAT_STALE_SECS (default 300: heartbeat older than this, from the
# pid still running, means the supervisor itself is hung).
DIR="${YIDMUSIC_DIR:-$(cd "$(dirname "$0")" && pwd)}"
cd "$DIR" || exit 1
SUPERVISOR_PATTERN="${SUPERVISOR_PATTERN:-[c]opier_supervisor\.sh}"
HEARTBEAT="${HEARTBEAT:-$DIR/.supervisor_heartbeat}"
HEARTBEAT_STALE_SECS="${HEARTBEAT_STALE_SECS:-300}"
CHECK=0
case "${1:-}" in --check|--dry-run) CHECK=1 ;; esac

log() { echo "watchdog $* $(date -Is)" >> supervisor.log; }
say() { echo "watchdog: $*"; }

exec 7>.watchdog.lock
if ! flock -n 7; then
  say "another watchdog is running, nothing to do"
  exit 0
fi

sup_pid=$(pgrep -f "$SUPERVISOR_PATTERN" | head -n 1)

# Hung supervisor: process alive but its own heartbeat is stale. Only act
# when the heartbeat names that exact pid, so a leftover heartbeat from a
# previous supervisor (or no heartbeat yet, e.g. the pre-heartbeat script)
# never gets a healthy supervisor killed.
if [ -n "$sup_pid" ] && [ -f "$HEARTBEAT" ]; then
  hb_pid=$(sed -n 's/^supervisor_pid=//p' "$HEARTBEAT" | head -n 1)
  hb_epoch=$(sed -n 's/^epoch=//p' "$HEARTBEAT" | head -n 1)
  now=$(date +%s)
  if [ "$hb_pid" = "$sup_pid" ] && [ -n "$hb_epoch" ] && \
     [ $((now - hb_epoch)) -gt "$HEARTBEAT_STALE_SECS" ]; then
    if [ "$CHECK" -eq 1 ]; then
      say "supervisor pid=$sup_pid HUNG (heartbeat $((now - hb_epoch))s old); would restart it"
      exit 0
    fi
    log "supervisor pid=$sup_pid hung (heartbeat $((now - hb_epoch))s old), killing it only"
    kill "$sup_pid" 2>/dev/null
    sleep 3
    kill -9 "$sup_pid" 2>/dev/null
    sup_pid=""
  fi
fi

if [ -n "$sup_pid" ]; then
  if [ -f "$HEARTBEAT" ]; then
    say "supervisor running pid=$sup_pid; $(grep -E '^(timestamp|state|current_batch)=' "$HEARTBEAT" | tr '\n' ' ')"
  else
    say "supervisor running pid=$sup_pid (no heartbeat file yet)"
  fi
  exit 0
fi

if [ "$CHECK" -eq 1 ]; then
  say "supervisor ABSENT; would start $DIR/copier_supervisor.sh"
  exit 0
fi

log "supervisor absent, starting it"
setsid nohup "$DIR/copier_supervisor.sh" >> supervisor.out 2>&1 < /dev/null 7>&- &
for _ in 1 2 3 4 5; do
  sleep 1
  sup_pid=$(pgrep -f "$SUPERVISOR_PATTERN" | head -n 1)
  [ -n "$sup_pid" ] && break
done
if [ -n "$sup_pid" ]; then
  log "supervisor started pid=$sup_pid"
  say "supervisor started pid=$sup_pid"
  exit 0
fi
log "FAILED to start supervisor"
say "FAILED to start supervisor (see supervisor.out)"
exit 1
