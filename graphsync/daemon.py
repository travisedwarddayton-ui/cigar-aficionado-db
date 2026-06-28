"""Long-running graphsync daemon: loads the Qwen-4096 embedder ONCE, then polls
Mongo on an interval and drains any new/updated valid ratings into FalkorDB.

Runs alongside the live crawl. Model stays warm across cycles (the embedder is a
process-level singleton), so only the first cycle pays the load cost.

Single-instance via flock (run_sync.sh). Idle cost per cycle when nothing is pending
is one indexed Mongo query — cheap, so we just keep polling rather than exiting.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone

from graphsync.sync_graph import run_once

INTERVAL = int(os.environ.get("CA_GRAPH_INTERVAL", "120"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def main():
    print(f"[{_now()}] [daemon] graphsync up, interval={INTERVAL}s", flush=True)
    while True:
        try:
            n = run_once()
            if n:
                print(f"[{_now()}] [daemon] graphed {n} record(s) this cycle", flush=True)
        except Exception as e:  # never let one bad cycle kill the daemon
            print(f"[{_now()}] [daemon] cycle error: {e!r}", flush=True)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
