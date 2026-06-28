#!/usr/bin/env bash
# Shared GPU embedding service (single Qwen-8B owner) on :8077. flock single-instance.
set -uo pipefail
export HOME=/home/deathstar
export HF_HOME=/mnt/projects/cache/huggingface
PROJ=/mnt/projects/dev/cigar-aficionado-db
LOCK="$PROJ/scratch/embed_service.lock"
LOG="$PROJ/scratch/embed_service.log"
cd "$PROJ" || exit 1; mkdir -p scratch
# NOTE: this process is the GPU owner — it must NOT be a client.
unset CA_EMBED_CLIENT
exec 9>"$LOCK"; flock -n 9 || { echo "embed_service already running"; exit 0; }
exec .venv/bin/python -m uvicorn graphsync.embed_service:app --host 127.0.0.1 --port 8078 >>"$LOG" 2>&1
