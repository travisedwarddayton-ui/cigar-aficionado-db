#!/usr/bin/env bash
# Qualitative ETL — watches cigargeeks-mirror/pages + cigarscanner-social, embeds new
# posts via the shared GPU service, loads into FalkorDB. flock single-instance.
set -uo pipefail
export HOME=/home/deathstar
export HF_HOME=/mnt/projects/cache/huggingface
export CA_EMBED_CLIENT=1   # use the shared GPU embed service (never load a local model)
PROJ=/mnt/projects/dev/cigar-aficionado-db
LOCK="$PROJ/scratch/forum_etl.lock"
LOG="$PROJ/scratch/forum_etl.log"
export CA_FORUM_INTERVAL="${CA_FORUM_INTERVAL:-90}"
cd "$PROJ" || exit 1; mkdir -p scratch
exec 9>"$LOCK"; flock -n 9 || exit 0
echo "=== $(date -Is) forum/social daemon start ===" >>"$LOG"
# constant background loop (single-instance); the */N cron is just a watchdog/restart
exec .venv/bin/python -m forum_etl.daemon >>"$LOG" 2>&1
