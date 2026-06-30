#!/usr/bin/env bash
# Self-sequencing multi-channel queue: wait for any in-flight transcription to finish, then
# download+transcribe each channel in youtube/channel_queue.tsv (one at a time, serial), then
# run ONE combined enrichment (finish_all) across ALL channels. Resumable per channel via archive.txt.
set -uo pipefail
cd /mnt/projects/dev/cigar-aficionado-db
export HOME=/home/deathstar HF_HOME=/mnt/projects/cache/huggingface
export PATH="$HOME/.deno/bin:$PATH"
PY=.venv/bin/python
QUEUE=youtube/channel_queue.tsv

echo "[queue] waiting for current transcription (Holt's) to finish…"
while ps -eo args | grep -q "[y]outube.download_serial"; do sleep 60; done
echo "[queue] GPU free for queue; processing $(grep -c . "$QUEUE") channels"

while IFS=$'\t' read -r name url; do
  [ -z "${name:-}" ] && continue
  echo "[queue] ===== $name ====="
  CIGAR_YT_CHANNEL="$name" CIGAR_YT_CHANNEL_URL="$url" SERIAL_DELAY=8 \
    $PY -m youtube.download_serial || echo "[queue] $name ended with error (continuing)"
done < "$QUEUE"

echo "[queue] all queued channels transcribed; running combined enrichment across ALL channels"
bash youtube/finish_all.sh || echo "[queue] finish_all error"
echo "[queue] QUEUE_DONE"
