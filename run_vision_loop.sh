#!/usr/bin/env bash
# Continuous VISION loop — VLM→RAG→AI-summary, newest-first, drains the backlog as fast as the
# shared GPU model-server allows. Separate process from the ingest daemon so they don't thrash
# the embed↔VLM GPU swap. flock single-instance.
set -uo pipefail
export HOME=/home/deathstar
export HF_HOME=/mnt/projects/cache/huggingface
export CA_EMBED_CLIENT=1   # use the shared GPU model-server (never load a local model)
PROJ=/mnt/projects/dev/cigar-aficionado-db
LOCK="$PROJ/scratch/vision_loop.lock"
LOG="$PROJ/scratch/vision_loop.log"
export CA_VISION_BATCH="${CA_VISION_BATCH:-60}"
export CA_VISION_IDLE_SLEEP="${CA_VISION_IDLE_SLEEP:-20}"
cd "$PROJ" || exit 1; mkdir -p scratch
exec 9>"$LOCK"; flock -n 9 || exit 0
echo "=== $(date -Is) vision loop start ===" >>"$LOG"
exec .venv/bin/python -m forum_etl.vision_loop >>"$LOG" 2>&1
