"""Constant background loop for the qualitative ETL — keeps the data model continuously
updated as files land in any of the watched drop directories.

Polls every CA_FORUM_INTERVAL seconds (default 90), embeds new posts via the shared GPU
service, upserts into FalkorDB. Single-instance via flock (run_forum_etl.sh). Idle cost
per cycle when nothing new is a cheap directory scan, so we just keep polling.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone

from forum_etl.etl import run_once, SOURCES
from forum_etl import vision_etl

INTERVAL = int(os.environ.get("CA_FORUM_INTERVAL", "90"))
# run the VLM vision pass every Nth cycle (it swaps the GPU model, so batch it)
VISION_EVERY = int(os.environ.get("CA_VISION_EVERY", "4"))
VISION_BATCH = int(os.environ.get("CA_VISION_BATCH", "60"))


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def main():
    dirs = ", ".join(s["name"] for s in SOURCES)
    print(f"[{_now()}] [forum-daemon] up, interval={INTERVAL}s, watching: {dirs}", flush=True)
    cycle = 0
    while True:
        cycle += 1
        try:
            r = run_once()
            if r.get("posts_done") or r.get("files_done"):
                print(f"[{_now()}] [forum-daemon] +{r.get('files_done',0)} files, "
                      f"+{r.get('posts_done',0)} posts", flush=True)
        except Exception as e:
            print(f"[{_now()}] [forum-daemon] cycle error: {e!r}", flush=True)
        # VISION pass (VLM → RAG → AI summary) — batched to amortize the GPU model swap
        if cycle % VISION_EVERY == 0:
            try:
                n = vision_etl.run_once(VISION_BATCH)
                if n:
                    print(f"[{_now()}] [forum-daemon] vision: +{n} posts enriched", flush=True)
            except Exception as e:
                print(f"[{_now()}] [forum-daemon] vision error: {e!r}", flush=True)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
