#!/usr/bin/env bash
# Self-healing, resumable Cigar Aficionado catalog crawl — designed to be cron-driven.
#
# Safe to fire on any schedule:
#   * flock -n  => NEVER overlaps a still-running crawl (the box-freeze guard; a crawl
#                  run can take hours, cron ticks in between are cheap no-ops).
#   * resumable => graph.py's discover skips ids already terminal in Mongo; 'blocked'
#                  is NON-terminal so each run retries blocked ids and makes progress.
#   * completeness short-circuit => once reconcile reports 100%, every future tick exits
#                  in <1s without launching a browser.
# Natural gaps between cron ticks also let the site's rate-WAF cool down between runs,
# which is gentler (and more effective) than one long-running hammering process.
set -uo pipefail

export HOME=/home/deathstar
PROJ=/mnt/projects/dev/cigar-aficionado-db
PY="$PROJ/.venv/bin/python"
LOCK="$PROJ/scratch/crawl.lock"
LOG="$PROJ/scratch/cron_crawl.log"

# --- crawl tuning (gentle: WAF is rate-sensitive on this IP) ---
export CA_LO=1 CA_HI=27000
export CA_POOL="${CA_POOL:-2}"            # low concurrency to stay under the WAF trigger
export CA_TRIP="${CA_TRIP:-5}"            # consecutive 403s before the breaker engages
export CA_COOLDOWN="${CA_COOLDOWN:-180}"  # base cooldown s (escalates 180*2^trip)
export CA_MAX_TRIPS="${CA_MAX_TRIPS:-5}"  # give up this run after N trips; next tick retries
export PLAYWRIGHT_BROWSERS_PATH="$HOME/.cache/ms-playwright"

cd "$PROJ" || exit 1
mkdir -p "$PROJ/scratch"

ts() { date -Is; }

# single-instance guard — fd 9 held for the life of this run
exec 9>"$LOCK"
if ! flock -n 9; then
  echo "$(ts) [skip] another crawl run holds the lock" >> "$LOG"
  exit 0
fi

# completeness short-circuit
if "$PY" -c "import sys; from store.mongo import get_collection; from crawler import reconcile; r=reconcile(get_collection(),1,27000); print('terminal',r['terminal'],'/',r['expected'],'missing',r['missing_count']); sys.exit(0 if r['complete'] else 1)" >> "$LOG" 2>&1; then
  echo "$(ts) [done] catalog complete — no work" >> "$LOG"
  exit 0
fi

echo "$(ts) [start] crawl run (pool=$CA_POOL cooldown=$CA_COOLDOWN max_trips=$CA_MAX_TRIPS)" >> "$LOG"
"$PY" graph.py >> "$LOG" 2>&1
rc=$?
echo "$(ts) [end] crawl run exited rc=$rc" >> "$LOG"
exit 0
