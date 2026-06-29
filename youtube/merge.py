"""Merge Cigars Daily commentary onto our cigars.

"Once we understand the transcripts we update that cigar commentary in our database":
for each video transcript we detect which cigars are discussed (Aho-Corasick over distinctive
blend names + brands), pull the surrounding sentences as the commentary excerpt, and attach a
`video_commentary[]` entry to the matched docs in cigar_master.cigars. Idempotent (re-running
rebuilds each video's contribution).

Run:  .venv/bin/python -m youtube.merge
"""
from __future__ import annotations

import re
from collections import defaultdict

import ahocorasick
from pymongo import MongoClient

DB = MongoClient("mongodb://127.0.0.1:27017").cigar_master
MIN_LEN = 9          # only match distinctive names (avoid short false positives)
EXCERPT_CHARS = 320


def _norm(s):
    return re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower())


def _norm_sp(s):
    return re.sub(r"\s+", " ", _norm(s)).strip()


def build_automaton():
    """name-phrase -> cigar_id, over distinctive blend names (+ 'brand line' fallbacks)."""
    A = ahocorasick.Automaton()
    n = 0
    for d in DB.cigars.find({}, {"name": 1, "brand": 1}):
        name = _norm_sp(d.get("name"))
        if name and len(name) >= MIN_LEN and len(name.split()) >= 2:
            A.add_word(name, (name, d["_id"]))
            n += 1
    A.make_automaton()
    print(f"[merge] automaton: {n} cigar name phrases", flush=True)
    return A


def _excerpt(text, idx, length):
    a = max(0, idx - EXCERPT_CHARS // 2)
    return text[a:a + EXCERPT_CHARS].strip()


def run():
    A = build_automaton()
    cig = DB.cigars
    vids = list(DB.youtube.find({"transcript": {"$exists": True, "$ne": ""}}))
    print(f"[merge] {len(vids)} transcribed videos", flush=True)

    # cigar_id -> list of commentary entries (rebuilt fresh each run)
    by_cigar = defaultdict(list)
    for v in vids:
        title = v.get("title") or ""
        text = _norm_sp(title + ". " + (v.get("transcript") or ""))
        hits = {}  # cigar_id -> (phrase, first_idx, count)
        for end_idx, (phrase, cid) in A.iter(text):
            cur = hits.get(cid)
            if cur is None:
                hits[cid] = [phrase, end_idx - len(phrase) + 1, 1]
            else:
                cur[2] += 1
        for cid, (phrase, idx, count) in hits.items():
            by_cigar[cid].append({
                "video_id": v["_id"], "title": title,
                "url": v.get("url") or f"https://youtu.be/{v['_id']}",
                "upload_date": v.get("upload_date"), "channel": v.get("channel"),
                "mentions": count, "matched": phrase,
                "excerpt": _excerpt(v.get("transcript") or "", max(0, idx), EXCERPT_CHARS),
            })

    # write: replace each cigar's video_commentary with the freshly computed set
    written = 0
    for cid, entries in by_cigar.items():
        entries.sort(key=lambda e: -e["mentions"])
        cig.update_one({"_id": cid}, {"$set": {"video_commentary": entries,
                                               "video_commentary_count": len(entries)}})
        written += 1
    print(f"[merge] attached commentary to {written} cigars "
          f"({sum(len(e) for e in by_cigar.values())} video links)", flush=True)
    # quick top list
    top = sorted(by_cigar.items(), key=lambda kv: -len(kv[1]))[:8]
    for cid, e in top:
        d = cig.find_one({"_id": cid}, {"name": 1})
        print(f"   {d.get('name')}: {len(e)} videos", flush=True)


if __name__ == "__main__":
    run()
