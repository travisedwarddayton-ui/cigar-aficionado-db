#!/usr/bin/env bash
# Periodic taxonomy normalization — explode newly-graphed cigars into Region/LeafType
# nodes. Idempotent (skips cigars already at TAXO_VERSION), CPU/graph-only (no GPU), so
# it runs safely alongside the embedder daemon and crawl. flock single-instance guard.
set -uo pipefail
export HOME=/home/deathstar
PROJ=/mnt/projects/dev/cigar-aficionado-db
PY="$PROJ/.venv/bin/python"
LOCK="$PROJ/scratch/normalize.lock"
LOG="$PROJ/scratch/normalize.log"
cd "$PROJ" || exit 1
mkdir -p "$PROJ/scratch"

exec 9>"$LOCK"
if ! flock -n 9; then exit 0; fi
echo "=== $(date -Is) normalize tick ===" >>"$LOG"
exec "$PY" -m graphsync.normalize_backfill >>"$LOG" 2>&1
