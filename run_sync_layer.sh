#!/usr/bin/env bash
# Incremental sync daemon: keeps Mongo cigar_master + the `cigar` graph fresh as ingestion
# writes into the build-source graphs. flock single-instance (cron tick / reconnect safe).
set -uo pipefail
export HOME=/home/deathstar
export HF_HOME=/mnt/projects/cache/huggingface
export CA_EMBED_CLIENT=1   # graph_layer embeds new cigars via the shared GPU service
PROJ=/mnt/projects/dev/cigar-aficionado-db
LOCK="$PROJ/scratch/sync_layer.lock"
LOG="$PROJ/scratch/sync_layer.log"
export SYNC_LAYER_INTERVAL="${SYNC_LAYER_INTERVAL:-600}"
cd "$PROJ" || exit 1; mkdir -p scratch
exec 9>"$LOCK"; flock -n 9 || { echo "sync_layer already running"; exit 0; }
echo "=== $(date -Is) sync_layer start ===" >>"$LOG"
exec .venv/bin/python -m sync_layer.daemon >>"$LOG" 2>&1
