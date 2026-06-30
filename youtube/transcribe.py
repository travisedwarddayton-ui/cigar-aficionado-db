"""Transcribe downloaded Cigars Daily audio with faster-whisper → Mongo cigar_master.youtube.

One doc per video: transcript (+ timestamped segments), metadata, and the top comments pulled
by yt-dlp. Idempotent + resumable (skips videos already transcribed). Processes whatever audio
is present, so it can run alongside the still-running download.

Run:  .venv/bin/python -m youtube.transcribe
Env:  YT_WHISPER_MODEL (default distil-large-v3), YT_WHISPER_DEVICE (cuda|cpu),
      YT_WHISPER_COMPUTE (default int8_float16 on cuda)
"""
from __future__ import annotations

import glob
import json
import os
from datetime import datetime, timezone

from pymongo import MongoClient

HERE = os.path.dirname(os.path.abspath(__file__))
AUDIO = HERE + "/audio"
META = HERE + "/meta"
CHANNEL = os.environ.get("CIGAR_YT_CHANNEL", "Cigars Daily")
MODEL = os.environ.get("YT_WHISPER_MODEL", "distil-large-v3")
DEVICE = os.environ.get("YT_WHISPER_DEVICE", "cuda")
COMPUTE = os.environ.get("YT_WHISPER_COMPUTE", "float16" if DEVICE == "cuda" else "int8")
BATCH = int(os.environ.get("YT_WHISPER_BATCH", "24"))  # GPU dedicated → saturate with batching


def _coll():
    return MongoClient("mongodb://127.0.0.1:27017").cigar_master.youtube


def _meta_for(vid):
    p = os.path.join(META, f"{vid}.info.json")
    if not os.path.exists(p):
        return {}
    try:
        d = json.load(open(p))
    except Exception:
        return {}
    comments = [{"author": c.get("author"), "text": c.get("text"),
                 "likes": c.get("like_count"), "time": c.get("_time_text"),
                 "id": c.get("id"), "parent": c.get("parent")}
                for c in (d.get("comments") or [])]
    return {"title": d.get("title"), "description": d.get("description"),
            "upload_date": d.get("upload_date"), "duration": d.get("duration"),
            "view_count": d.get("view_count"), "like_count": d.get("like_count"),
            "url": d.get("webpage_url") or f"https://youtu.be/{vid}",
            "tags": d.get("tags") or [], "comments": comments}


def run():
    coll = _coll()
    coll.create_index("upload_date")
    files = sorted(glob.glob(f"{AUDIO}/*"))
    files = [f for f in files if not f.endswith((".part", ".ytdl"))]
    todo = []
    for f in files:
        vid = os.path.splitext(os.path.basename(f))[0]
        d = coll.find_one({"_id": vid}, {"transcript": 1})
        if not d or not d.get("transcript"):
            todo.append((vid, f))
    print(f"[yt] {len(files)} audio files, {len(todo)} to transcribe "
          f"(model={MODEL} device={DEVICE} {COMPUTE})", flush=True)
    if not todo:
        return

    from faster_whisper import WhisperModel, BatchedInferencePipeline
    model = WhisperModel(MODEL, device=DEVICE, compute_type=COMPUTE)
    batched = BatchedInferencePipeline(model=model)
    print(f"[yt] model loaded (batched, batch_size={BATCH})", flush=True)

    for i, (vid, path) in enumerate(todo, 1):
        try:
            segments, info = batched.transcribe(path, batch_size=BATCH, vad_filter=True,
                                                language="en")
            segs, parts = [], []
            for s in segments:
                segs.append({"start": round(s.start, 2), "end": round(s.end, 2),
                             "text": s.text.strip()})
                parts.append(s.text.strip())
            text = " ".join(parts).strip()
            meta = _meta_for(vid)
            doc = {"_id": vid, "channel": CHANNEL, "transcript": text, "segments": segs,
                   "n_comments": len(meta.get("comments") or []),
                   "transcribed_at": datetime.now(timezone.utc).isoformat(), **meta}
            coll.replace_one({"_id": vid}, doc, upsert=True)
            print(f"[yt] {i}/{len(todo)} {vid} '{(meta.get('title') or '')[:50]}' "
                  f"{len(text)} chars, {len(segs)} segs, {doc['n_comments']} comments", flush=True)
        except Exception as e:
            print(f"[yt] {i}/{len(todo)} {vid} ERROR {e!r}", flush=True)
    print(f"[yt] done; cigar_master.youtube now {coll.estimated_document_count()} videos", flush=True)


if __name__ == "__main__":
    run()
