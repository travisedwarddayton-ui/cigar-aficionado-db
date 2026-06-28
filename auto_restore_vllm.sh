#!/usr/bin/env bash
# Auto-restore vLLM once the cigar database build is DONE.
#
# "Done" = crawl reconcile reports COMPLETE (0 missing) AND the FalkorDB graph has caught
# up (0 valid ratings left to embed). Until both hold, this is a cheap no-op cron tick.
#
# On trigger (runs exactly once, guarded by a sentinel):
#   1. remove the graphsync cron lines (the card is handed back to vLLM; build is finished)
#   2. stop the GPU embedder daemon and wait for VRAM to free
#   3. relaunch vLLM (qwen3-30b on :8000) detached via serve.sh
#
# Manual restore at any time is in STATE.md. To re-arm this guard, delete the sentinel.
set -uo pipefail
export HOME=/home/deathstar
PROJ=/mnt/projects/dev/cigar-aficionado-db
PY="$PROJ/.venv/bin/python"
LOCK="$PROJ/scratch/restore.lock"
SENTINEL="$PROJ/scratch/vllm_restored"
LOG="$PROJ/scratch/auto_restore.log"
SERVE="/mnt/projects/dev/local-llm-server/serve.sh"
cd "$PROJ" || exit 1

exec 9>"$LOCK"; flock -n 9 || exit 0
[[ -f "$SENTINEL" ]] && exit 0
ts() { date -Is; }

# 1) crawl complete? (monitor writes 'COMPLETE      : True' into status.txt at 100%)
grep -qE 'COMPLETE +: True' scratch/status.txt 2>/dev/null || exit 0

# 2) graph fully caught up? (no valid Mongo doc still awaiting embedding)
pending=$("$PY" - <<'PY' 2>/dev/null
from store.mongo import get_collection
c = get_collection()
print(c.count_documents({"_status": "valid", "_graphed_at": {"$exists": False}}))
PY
)
if [[ "$pending" != "0" ]]; then
  echo "$(ts) crawl COMPLETE but graph pending=$pending — waiting" >>"$LOG"
  exit 0
fi

echo "$(ts) BUILD DONE (crawl complete + graph caught up) — restoring vLLM" >>"$LOG"

# 1. hand the card back: stop everything that holds the GPU embedder, stop relaunchers.
#    NOTE: the embed_service is the GPU owner; graphsync daemon + forum ETL are its clients.
#    This will PAUSE forum/social embedding too — see STATE.md tradeoff note.
( crontab -l 2>/dev/null | grep -vE 'run_sync.sh|run_embed_service.sh|run_forum_etl.sh' ) | crontab -
pkill -f 'graphsync.daemon' 2>/dev/null
pkill -f 'forum_etl' 2>/dev/null
pkill -f 'graphsync.embed_service' 2>/dev/null
sleep 2
pkill -9 -f 'graphsync.daemon|graphsync.embed_service' 2>/dev/null || true

# 2. wait for the 16 GB embedder to release
free=0
for _ in $(seq 1 90); do
  free=$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits 2>/dev/null | head -1)
  [[ "${free:-0}" -ge 20000 ]] && break
  sleep 2
done
echo "$(ts) free VRAM=${free} MiB — launching vLLM" >>"$LOG"

# 3. relaunch vLLM detached
setsid --fork "$SERVE" </dev/null >/dev/null 2>&1
touch "$SENTINEL"
echo "$(ts) vLLM restore launched (qwen3-30b :8000); graphsync cron removed; sentinel set" >>"$LOG"
