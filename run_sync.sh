#!/usr/bin/env bash
# Launch the detached graphsync daemon (Mongo -> Qwen-4096 embeddings -> FalkorDB).
# flock single-instance guard so re-running (cron tick, SSH reconnect, @reboot) never
# spawns a second daemon. The daemon loads the 8B embedder once and stays resident.
set -uo pipefail
export HOME=/home/deathstar
export HF_HOME=/mnt/projects/cache/huggingface
PROJ=/mnt/projects/dev/cigar-aficionado-db
PY="$PROJ/.venv/bin/python"
LOCK="$PROJ/scratch/graphsync.lock"
LOG="$PROJ/scratch/graphsync.log"
export CA_GRAPH_INTERVAL="${CA_GRAPH_INTERVAL:-120}"
export CA_GRAPH_BATCH="${CA_GRAPH_BATCH:-32}"
# Use the shared GPU embed service (single 8B owner) — never load a 2nd model here.
export CA_EMBED_CLIENT=1
cd "$PROJ" || exit 1
mkdir -p "$PROJ/scratch"

exec 9>"$LOCK"
if ! flock -n 9; then
  echo "graphsync already running" >&2
  exit 0
fi
# hold the lock for the life of the python process; append to log
exec "$PY" -m graphsync.daemon >>"$LOG" 2>&1
