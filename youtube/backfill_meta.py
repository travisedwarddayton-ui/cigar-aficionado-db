"""Backfill missing metadata (title + comments) for videos that were transcribed from
audio-only downloads (no info.json). Fetches info.json + top comments per video (paced,
cookies for age-restricted), then updates the cigar_master.youtube doc — transcript untouched.

Run:  PATH=$HOME/.deno/bin:$PATH .venv/bin/python -m youtube.backfill_meta
"""
from __future__ import annotations

import os
import subprocess
import time

from pymongo import MongoClient

from youtube.transcribe import META, _meta_for, _coll

HERE = os.path.dirname(os.path.abspath(__file__))
COOKIES = HERE + "/cookies.txt"
DELAY = int(os.environ.get("META_DELAY", "6"))


def main():
    coll = _coll()
    ids = [d["_id"] for d in coll.find(
        {"transcript": {"$ne": ""}, "title": {"$in": [None, ""]}}, {"_id": 1})]
    print(f"[meta] backfilling {len(ids)} videos missing title/comments", flush=True)
    ok = fail = 0
    for i, vid in enumerate(ids, 1):
        cmd = ["yt-dlp", "--skip-download", "--write-info-json", "--write-comments",
               "--extractor-args", "youtube:max_comments=200,all,100,10;comment_sort=top",
               "-t", "sleep", "--sleep-requests", "2", "--retries", "2",
               "--paths", f"infojson:{META}", "-o", "%(id)s.%(ext)s"]
        if os.path.exists(COOKIES):
            cmd += ["--cookies", COOKIES]
        cmd.append(f"https://www.youtube.com/watch?v={vid}")
        subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        meta = _meta_for(vid)
        if meta.get("title"):
            coll.update_one({"_id": vid}, {"$set": {
                "title": meta.get("title"), "description": meta.get("description"),
                "upload_date": meta.get("upload_date"), "duration": meta.get("duration"),
                "view_count": meta.get("view_count"), "like_count": meta.get("like_count"),
                "url": meta.get("url"), "tags": meta.get("tags") or [],
                "comments": meta.get("comments") or [], "n_comments": len(meta.get("comments") or [])}})
            ok += 1
            if i % 10 == 0 or i == len(ids):
                print(f"[meta] {i}/{len(ids)} ok={ok} fail={fail} (last: '{meta['title'][:40]}' "
                      f"{len(meta.get('comments') or [])} comments)", flush=True)
        else:
            fail += 1
        time.sleep(DELAY)
    print(f"[meta] DONE ok={ok} fail={fail}", flush=True)


if __name__ == "__main__":
    main()
