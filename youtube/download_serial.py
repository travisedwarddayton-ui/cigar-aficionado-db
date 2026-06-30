"""Finish the Cigars Daily download the GENTLE way: one video at a time — download its audio +
comments, transcribe it immediately, then move to the next with a delay. Serial + paced avoids
the burst that got us YouTube-rate-limited on the bulk pass.

Resumable: skips ids already in archive.txt / already transcribed. Whisper loaded once.

Run:  .venv/bin/python -m youtube.download_serial     (needs the GPU free for Whisper)
Env:  SERIAL_DELAY (sec between videos, default 12)
"""
from __future__ import annotations

import glob
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone

from youtube.transcribe import (AUDIO, META, CHANNEL, MODEL, DEVICE, COMPUTE, BATCH,
                                _coll, _meta_for)

HERE = os.path.dirname(os.path.abspath(__file__))
ARCHIVE = HERE + "/archive.txt"
COOKIES = HERE + "/cookies.txt"   # exported Firefox jar (age-restricted videos need login)
CH_URL = os.environ.get("CIGAR_YT_CHANNEL_URL",
                        "https://www.youtube.com/channel/UCmsHB4Gx7rYOaAP25d76C3w/videos")
DELAY = int(os.environ.get("SERIAL_DELAY", "12"))
KEEP_AUDIO = os.environ.get("YT_KEEP_AUDIO", "0") == "1"  # default: delete audio after transcribe
CHUNK = int(os.environ.get("YT_CHUNK", "0"))   # >0: stop after N transcribed (for orchestrator)
MAX_DUR = int(os.environ.get("YT_MAX_DUR", "7200"))  # skip > 2h (ambiance/compilations/fireplaces)
MIN_FREE_GB = int(os.environ.get("YT_MIN_FREE_GB", "20"))  # hard guard: stop if disk gets low


def _free_gb():
    return shutil.disk_usage(AUDIO).free / 1e9


def _archived():
    ids = set()
    try:
        for line in open(ARCHIVE):
            parts = line.split()
            if parts:
                ids.add(parts[-1])
    except FileNotFoundError:
        pass
    return ids


def _all_ids():
    out = subprocess.run(["yt-dlp", "--flat-playlist", "--print", "%(id)s", CH_URL],
                         capture_output=True, text=True, timeout=180)
    return [x.strip() for x in out.stdout.splitlines() if x.strip()]


def _download_one(vid):
    """Audio + info.json + top comments for ONE video, politely. Returns audio path or None."""
    cmd = ["yt-dlp", "-f", "bestaudio", "--no-overwrites",
           "--write-info-json", "--write-comments",
           "--match-filter", f"duration < {MAX_DUR}",
           "--extractor-args", "youtube:max_comments=200,all,100,10;comment_sort=top",
           "-t", "sleep", "--sleep-requests", "2", "--retries", "3",
           "--paths", f"home:{AUDIO}", "--paths", f"infojson:{META}",
           "-o", "%(id)s.%(ext)s"]
    if os.path.exists(COOKIES):           # auth for age-restricted videos
        cmd += ["--cookies", COOKIES]
    cmd.append(f"https://www.youtube.com/watch?v={vid}")
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    out = (r.stderr + r.stdout).lower()
    if "rate-limited" in out:
        return "RATELIMIT"
    if "does not pass filter" in out or "skipping" in out:
        return "FILTERED"   # too long (ambiance/compilation) — skip permanently
    files = glob.glob(f"{AUDIO}/{vid}.*")
    files = [f for f in files if not f.endswith((".part", ".info.json"))]
    return files[0] if files else None


def main():
    from faster_whisper import WhisperModel, BatchedInferencePipeline
    coll = _coll()
    remaining = [v for v in _all_ids() if v not in _archived()]
    print(f"[serial] {len(remaining)} videos remaining (delay {DELAY}s)", flush=True)
    model = WhisperModel(MODEL, device=DEVICE, compute_type=COMPUTE)
    batched = BatchedInferencePipeline(model=model)
    print(f"[serial] whisper loaded ({MODEL})", flush=True)

    done = rl = fail = 0
    for i, vid in enumerate(remaining, 1):
        if coll.find_one({"_id": vid, "transcript": {"$ne": ""}}):
            continue
        if _free_gb() < MIN_FREE_GB:        # hard disk guard
            print(f"[serial] ABORT: only {_free_gb():.1f}GB free (< {MIN_FREE_GB}GB) — "
                  f"stopping to protect disk", flush=True)
            break
        path = _download_one(vid)
        if path == "RATELIMIT":
            rl += 1
            print(f"[serial] {i}/{len(remaining)} {vid} rate-limited → backoff 90s", flush=True)
            time.sleep(90)
            continue
        if path == "FILTERED":
            with open(ARCHIVE, "a") as a:
                a.write(f"youtube {vid}\n")   # too long (ambiance) — skip permanently
            print(f"[serial] {i}/{len(remaining)} {vid} skipped (> {MAX_DUR}s)", flush=True)
            continue
        if not path:
            fail += 1
            print(f"[serial] {i}/{len(remaining)} {vid} no audio (unavailable?)", flush=True)
            time.sleep(DELAY)
            continue
        try:
            segs, parts = [], []
            for s in batched.transcribe(path, batch_size=BATCH, vad_filter=True, language="en")[0]:
                segs.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()})
                parts.append(s.text.strip())
            meta = _meta_for(vid)
            doc = {"_id": vid, "channel": CHANNEL, "transcript": " ".join(parts).strip(),
                   "segments": segs, "n_comments": len(meta.get("comments") or []),
                   "transcribed_at": datetime.now(timezone.utc).isoformat(), **meta}
            coll.replace_one({"_id": vid}, doc, upsert=True)
            with open(ARCHIVE, "a") as a:
                a.write(f"youtube {vid}\n")
            if not KEEP_AUDIO:           # disk hygiene: transcript+comments now in Mongo
                for f in [path] + glob.glob(f"{META}/{vid}*.json"):
                    try:
                        os.remove(f)
                    except OSError:
                        pass
            done += 1
            print(f"[serial] {i}/{len(remaining)} {vid} OK '{(meta.get('title') or '')[:45]}' "
                  f"{len(parts)} segs, {doc['n_comments']} comments (done={done})", flush=True)
        except Exception as e:
            fail += 1
            print(f"[serial] {i}/{len(remaining)} {vid} transcribe error {e!r}", flush=True)
        if CHUNK and done >= CHUNK:
            print(f"[serial] chunk limit {CHUNK} reached — exiting for enrichment", flush=True)
            break
        time.sleep(DELAY)
    print(f"[serial] FINISHED: +{done} transcribed, {rl} rate-limit hits, {fail} failed; "
          f"total in db {coll.estimated_document_count()}", flush=True)


if __name__ == "__main__":
    main()
