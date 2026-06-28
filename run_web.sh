#!/usr/bin/env bash
# Personal Cigar Base web app — FastAPI/uvicorn over the FalkorDB cigar_knowledge graph.
set -uo pipefail
export HOME=/home/deathstar
PROJ=/mnt/projects/dev/cigar-aficionado-db
LOCK="$PROJ/scratch/webapp.lock"
cd "$PROJ" || exit 1
mkdir -p scratch
exec 9>"$LOCK"; flock -n 9 || { echo "webapp already running"; exit 0; }
exec .venv/bin/python -m uvicorn webapp.server:app --host 0.0.0.0 --port 8088 >>scratch/webapp.log 2>&1
