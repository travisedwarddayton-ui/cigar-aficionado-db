#!/usr/bin/env bash
# Detached launcher for the cigar webapp (survives the calling shell's exit).
cd /mnt/projects/dev/cigar-aficionado-db
export HOME=/home/deathstar CA_EMBED_CLIENT=1
nohup setsid .venv/bin/python -m uvicorn webapp.server:app \
  --host 0.0.0.0 --port 8088 >> scratch/webapp.log 2>&1 < /dev/null &
echo "launched webapp PID $!"
