"""Continuous VISION loop — drains the VLM→RAG→AI-summary backlog as fast as the single
GPU model-server allows, newest-first.

Separate process from the ingest daemon (forum_etl.daemon) on purpose: enrichment never
waits on the 90 s ingest poll, and the two never thrash the one GPU model-server that swaps
between the 8 B embedder and the VLM. Single-instance via flock (run_vision_loop.sh).

Loop discipline:
  * work available  → process a batch, immediately loop again (no idle wait)
  * backlog empty   → sleep CA_VISION_IDLE_SLEEP, then re-check (new posts keep arriving)
  * error           → log, back off one idle interval, continue

Throughput note: on the single 4090 each batch pays the embed↔VLM swap. A resident VLM on a
second card would remove that swap and let this loop run swap-free, the bottleneck that keeps
enrichment (~1.5k posts/hr here) below the ingest rate (~3–5k/hr).
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone

from forum_etl import vision_etl

BATCH = int(os.environ.get("CA_VISION_BATCH", "60"))
IDLE_SLEEP = int(os.environ.get("CA_VISION_IDLE_SLEEP", "20"))


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def main():
    print(f"[{_now()}] [vision-loop] up, batch={BATCH}, newest-first, continuous", flush=True)
    while True:
        try:
            n = vision_etl.run_once(BATCH)
        except Exception as e:
            print(f"[{_now()}] [vision-loop] error: {e!r}", flush=True)
            time.sleep(IDLE_SLEEP)
            continue
        if n:
            print(f"[{_now()}] [vision-loop] +{n} enriched", flush=True)
        else:
            time.sleep(IDLE_SLEEP)  # backlog drained — wait for new posts to land


if __name__ == "__main__":
    main()
