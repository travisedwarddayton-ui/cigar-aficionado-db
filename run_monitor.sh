#!/usr/bin/env bash
# Launch the detached status monitor. flock single-instance guard so re-running
# (e.g. after an SSH reconnect) never spawns a second monitor.
set -uo pipefail
export HOME=/home/deathstar
PROJ=/mnt/projects/dev/cigar-aficionado-db
PY="$PROJ/.venv/bin/python"
LOCK="$PROJ/scratch/monitor.lock"
export CA_MON_INTERVAL="${CA_MON_INTERVAL:-120}"
cd "$PROJ" || exit 1
mkdir -p "$PROJ/scratch"

exec 9>"$LOCK"
if ! flock -n 9; then
  echo "monitor already running" >&2
  exit 0
fi
# hold the lock for the life of the python process
exec "$PY" monitor.py
