"""LangGraph: Cigars Daily transcripts → per-cigar commentary, as explicit phases.

  load_index → EXTRACT → MAP → AGGREGATE → report → END

Phases (each a distinct, resumable LangGraph node):
  EXTRACT   — Qwen3-30B (:8000) reads each video and FREELY extracts the specific cigars
              discussed, splitting the transcript (and the comments) into segments per cigar.
              Stores RAW mentions (cigar_text + the segment/comment text) — no catalog ids yet.
  MAP       — resolves every extracted mention → a catalog cigar via the DOCUMENTED registry
              cigar_master.cigar_name_map (override > cached > computed token-overlap). The
              registry is the reusable, auditable, corrigible crosswalk for ALL future mappings.
              Re-runnable without re-running the LLM (e.g. after overrides / catalog growth).
  AGGREGATE — rebuilds cigar_master.cigars.commentary from the mapped attributions.

Idempotent + resumable: extraction staged per-video in cigar_master.video_attribution.

Run:  .venv/bin/python -m youtube.commentary_graph   (needs vLLM :8000 up)
"""
from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import TypedDict

import requests
from langgraph.graph import StateGraph, END
from pymongo import MongoClient, UpdateOne

DB = MongoClient("mongodb://127.0.0.1:27017").cigar_master
LLM_URL = os.environ.get("LLM_URL", "http://127.0.0.1:8000/v1/chat/completions")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen3-30b")
BATCH = int(os.environ.get("CMT_BATCH", "8"))
MAX_SEGS = int(os.environ.get("CMT_MAX_SEGS", "400"))
MAX_COMMENTS = int(os.environ.get("CMT_MAX_COMMENTS", "200"))
MAP_MIN = float(os.environ.get("CMT_MAP_MIN", "0.6"))


def _toks(s):
    return [t for t in re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower()).split() if len(t) >= 2]


def _now():
    return datetime.now(timezone.utc).isoformat()


# ================================================================ catalog index
def build_index():
    tok2ids, meta = defaultdict(set), {}
    for d in DB.cigars.find({}, {"name": 1, "brand": 1}):
        ts = set(_toks(d.get("name")))
        if not ts:
            continue
        meta[d["_id"]] = {"name": d.get("name"), "toks": ts}
        for t in ts:
            if len(t) >= 3:
                tok2ids[t].add(d["_id"])
    return dict(tok2ids), meta


def _clean_toks(name):
    """Mention tokens minus size noise (10x100, 1-3 digit ring gauges, 'x'); KEEP 4-digit years."""
    out = set()
    for t in _toks(name):
        if re.fullmatch(r"\d+x\d+", t) or re.fullmatch(r"\d{1,3}", t) or t == "x":
            continue
        out.add(t)
    return out


# ================================================================ EXTRACT phase
def _llm_json(prompt, max_tokens=2200):
    body = {"model": LLM_MODEL, "temperature": 0, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content":
                          "You analyse cigar-review content and attribute it to the specific "
                          "cigars discussed. Reply with ONLY valid JSON."},
                         {"role": "user", "content": prompt}]}
    for _ in range(3):
        try:
            r = requests.post(LLM_URL, json=body, timeout=240)
            txt = r.json()["choices"][0]["message"]["content"]
            m = re.search(r"\{.*\}", txt, re.S)
            return json.loads(m.group(0)) if m else {}
        except Exception:
            continue
    return {}


def _prompt(kind, title, numbered):
    unit = "transcript segments" if kind == "transcript" else "viewer comments"
    return (f"Cigars Daily video: {title}\n\n"
            f"Below are numbered {unit}. Identify each SPECIFIC cigar product discussed and list "
            f"the indices that talk about it. Use the cigar's real brand + line name as stated "
            f"(e.g. \"Padron 1964 Anniversary\", \"Liga Privada T52\"). A cigar usually stays the "
            f"topic until another is introduced — use that to assign {unit} that don't name a "
            f"cigar explicitly. Ignore intro/outro/sponsor/generic chatter. Output JSON exactly:\n"
            f'{{"cigars":[{{"name":"<brand and line>","idx":[<indices>]}}]}}\n\n'
            f"Numbered {unit}:\n{numbered}")


def extract_video(v):
    """LLM extraction only — RAW mentions, no catalog mapping (that's the MAP phase)."""
    title = v.get("title") or ""
    segs = (v.get("segments") or [])[:MAX_SEGS]
    comments = [c for c in (v.get("comments") or []) if c.get("text")][:MAX_COMMENTS]
    res = {"_id": v["_id"], "title": title, "url": v.get("url"),
           "upload_date": v.get("upload_date"), "channel": v.get("channel"),
           "transcript_mentions": [], "comment_mentions": [], "extracted_at": _now()}

    numbered = "\n".join(f"[{i}] {s['text']}" for i, s in enumerate(segs))
    for c in _llm_json(_prompt("transcript", title, numbered)).get("cigars", []):
        idxs = sorted(i for i in c.get("idx", []) if isinstance(i, int) and 0 <= i < len(segs))
        if not idxs or not c.get("name"):
            continue
        res["transcript_mentions"].append({
            "cigar_text": c["name"], "text": " ".join(segs[i]["text"] for i in idxs),
            "start": segs[idxs[0]].get("start"), "end": segs[idxs[-1]].get("end"),
            "n_segments": len(idxs)})

    if comments:
        cnum = "\n".join(f"[{i}] {c['text'][:300]}" for i, c in enumerate(comments))
        for c in _llm_json(_prompt("comments", title, cnum)).get("cigars", []):
            idxs = [i for i in c.get("idx", []) if isinstance(i, int) and 0 <= i < len(comments)]
            if not idxs or not c.get("name"):
                continue
            res["comment_mentions"].append({
                "cigar_text": c["name"],
                "comments": [{"author": comments[i].get("author"), "text": comments[i].get("text"),
                              "likes": comments[i].get("likes")} for i in idxs]})
    return res


# ================================================================ MAP phase (registry)
def _compute_map(name, tok2ids, meta):
    et = _clean_toks(name)
    if len(et) < 2:
        return None, 0.0
    cand = set()
    for t in et:
        if len(t) >= 3:
            cand |= tok2ids.get(t, set())
    best, best_score = None, 0.0
    for cid in cand:
        ct = meta[cid]["toks"]
        inter = len(et & ct)
        if inter < 2:
            continue
        cover = max(inter / len(et), inter / len(ct))
        if cover > best_score or (cover == best_score and best and len(ct) < len(meta[best]["toks"])):
            best, best_score = cid, cover
    return (best, best_score) if best_score >= MAP_MIN else (None, best_score)


def _key(name):
    return " ".join(sorted(_clean_toks(name)))


def resolve_mention(name, tok2ids, meta):
    """PASS 1 — token-overlap resolution, documented in the registry: override > cached >
    computed. (Embedding fallback for the still-null ones happens in PASS 2.)"""
    key = _key(name)
    if not key:
        return None
    reg = DB.cigar_name_map.find_one({"_id": key})
    if reg is not None and (reg.get("override") or reg.get("cigar_id") is not None):
        DB.cigar_name_map.update_one({"_id": key}, {"$inc": {"count": 1}, "$set": {"last_seen": _now()}})
        return reg.get("cigar_id")
    cid, score = _compute_map(name, tok2ids, meta)
    DB.cigar_name_map.update_one({"_id": key}, {
        "$set": {"mention": name, "cigar_id": cid,
                 "cigar_name": meta.get(cid, {}).get("name") if cid is not None else None,
                 "score": round(score, 3), "method": "token-overlap-v1", "override": False,
                 "last_seen": _now()},
        "$inc": {"count": 1}, "$setOnInsert": {"first_seen": _now()}}, upsert=True)
    return cid


# ---- PASS 2: embedding fuzzy-fallback (semantic name match for spelling variants etc.) ----
EMB_MIN = float(os.environ.get("CMT_EMB_MIN", "0.72"))
_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "catalog_name_emb.npz")
# generic cigar words that DON'T count as a distinctive shared token for the fallback gate
_GENERIC = {"edition", "series", "cool", "factory", "daily", "reserve", "reserva", "special",
            "especial", "classic", "vintage", "anniversary", "anniversario", "limited", "selection",
            "seleccion", "maduro", "habano", "natural", "connecticut", "corojo", "oscuro", "claro",
            "toro", "robusto", "churchill", "lancero", "corona", "gordo", "gorda", "torpedo",
            "cigars", "cigar", "leaf", "blend", "sampler", "samples", "the", "and", "box"}


def _embed(texts):
    """Embed via the shared GPU embed service (Qwen3-Embedding-8B). Chunked."""
    from graphsync import embedder
    out = []
    for i in range(0, len(texts), 1024):
        out.extend(embedder.embed_texts(texts[i:i + 1024], batch_size=64))
    return out


class NameMatcher:
    """Catalog cigar-NAME embedding index for nearest-name fallback when token-overlap fails."""
    def __init__(self, meta):
        import numpy as np
        self.np = np
        ids = list(meta.keys())
        names = [meta[i]["name"] or "" for i in ids]
        mat = None
        if os.path.exists(_CACHE):
            z = np.load(_CACHE, allow_pickle=True)
            if len(z["ids"]) == len(ids) and list(z["ids"]) == [str(i) for i in ids]:
                mat = z["mat"]
        if mat is None:
            print(f"[cmt][map] embedding {len(names)} catalog cigar names…", flush=True)
            mat = np.asarray(_embed(names), dtype="float32")
            mat /= (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9)
            np.savez(_CACHE, ids=np.array([str(i) for i in ids]), mat=mat)
        self.ids, self.mat = ids, mat

    def match_batch(self, mentions):
        if not mentions:
            return {}
        np = self.np
        mv = np.asarray(_embed(mentions), dtype="float32")
        mv /= (np.linalg.norm(mv, axis=1, keepdims=True) + 1e-9)
        sims = mv @ self.mat.T
        out = {}
        for m, row in zip(mentions, sims):
            j = int(row.argmax())
            out[m] = (self.ids[j], float(row[j]))
        return out


# ================================================================ graph nodes
class S(TypedDict, total=False):
    _todo: list
    tok2ids: object
    meta: object
    extracted: int
    rounds: int


def load_index(state: S) -> S:
    DB.video_attribution.create_index("extracted_at")
    DB.cigar_name_map.create_index("cigar_id")
    DB.cigar_name_map.create_index("override")
    tok2ids, meta = build_index()
    total = DB.youtube.count_documents({"transcript": {"$ne": ""}})
    done = DB.video_attribution.count_documents({"transcript_mentions": {"$exists": True}})
    print(f"[cmt] catalog index: {len(meta)} cigars; {total} transcribed videos, {done} extracted",
          flush=True)
    return {"tok2ids": tok2ids, "meta": meta, "extracted": 0, "rounds": 0}


def extract(state: S) -> S:
    done = {d["_id"] for d in DB.video_attribution.find(
        {"transcript_mentions": {"$exists": True}}, {"_id": 1})}
    todo = [v for v in DB.youtube.find({"transcript": {"$ne": ""}}) if v["_id"] not in done][:BATCH]
    if not todo:
        return {"_todo": []}
    with ThreadPoolExecutor(max_workers=BATCH) as ex:
        results = list(ex.map(extract_video, todo))
    DB.video_attribution.bulk_write(
        [UpdateOne({"_id": r["_id"]}, {"$set": r}, upsert=True) for r in results], ordered=False)
    n = state["extracted"] + len(results)
    hits = sum(1 for r in results if r["transcript_mentions"])
    print(f"[cmt][extract] round {state['rounds']+1}: +{len(results)} videos "
          f"({hits} with cigar mentions), total {n}", flush=True)
    return {"_todo": todo, "extracted": n, "rounds": state["rounds"] + 1}


def registry_lookup(name):
    r = DB.cigar_name_map.find_one({"_id": _key(name)}, {"cigar_id": 1})
    return r.get("cigar_id") if r else None


def map_phase(state: S) -> S:
    """Resolve mentions → catalog cigars, then write per-video mapped attribution.
    PASS 1 token-overlap → PASS 2 embedding fuzzy-fallback (semantic name NN) → PASS 3 apply."""
    tok2ids, meta = state["tok2ids"], state["meta"]
    docs = list(DB.video_attribution.find({"transcript_mentions": {"$exists": True}}))
    mentions = {tm["cigar_text"] for a in docs for tm in a.get("transcript_mentions", [])}
    mentions |= {cm["cigar_text"] for a in docs for cm in a.get("comment_mentions", [])}

    # PASS 1 — token overlap
    for m in mentions:
        resolve_mention(m, tok2ids, meta)

    # PASS 2 — embedding fuzzy-fallback for the still-unmapped (needs embed service)
    fb_linked = 0
    try:
        matcher = NameMatcher(meta)
        unmapped = [m for m in mentions
                    if DB.cigar_name_map.find_one(
                        {"_id": _key(m), "override": {"$ne": True}, "cigar_id": None}, {"_id": 1})]
        res = matcher.match_batch(unmapped)
        rejected = 0
        for m, (cid, sim) in res.items():
            if cid is None or sim < EMB_MIN:
                continue
            cid_i = int(cid) if str(cid).lstrip("-").isdigit() else cid
            # GROUNDING GATE: the semantic NN must share >=1 DISTINCTIVE token (not a generic
            # cigar word) with the matched cigar — kills blind neighbours (humidors/coolers/
            # lighters → random cigar) and generic-word coincidences (…Cool-a-dor→…Cool Brew)
            # while keeping spelling/transcription variants that share a real line/brand token.
            if len((_clean_toks(m) & meta[cid_i]["toks"]) - _GENERIC) < 1:
                rejected += 1
                continue
            DB.cigar_name_map.update_one({"_id": _key(m), "override": {"$ne": True}}, {"$set": {
                "cigar_id": cid_i, "cigar_name": meta.get(cid_i, {}).get("name"),
                "score": round(sim, 3), "method": "embedding-fallback", "last_seen": _now()}})
            fb_linked += 1
        print(f"[cmt][map] embedding fallback: {len(unmapped)} unmapped → +{fb_linked} linked, "
              f"{rejected} rejected by token gate (>= {EMB_MIN} cos + shared token)", flush=True)
    except Exception as e:
        print(f"[cmt][map] embedding fallback SKIPPED ({e!r}); embed service down?", flush=True)

    # PASS 3 — apply registry to each video
    n_vids = n_mentions = linked = 0
    for a in docs:
        tbc, cbc = {}, {}
        for tm in a.get("transcript_mentions", []):
            n_mentions += 1
            cid = registry_lookup(tm["cigar_text"])
            if cid is None:
                continue
            linked += 1
            k = str(cid)
            if k in tbc:
                tbc[k]["text"] += " " + tm["text"]
                tbc[k]["n_segments"] += tm["n_segments"]
            else:
                tbc[k] = {"cigar_text": tm["cigar_text"], "text": tm["text"],
                          "start": tm.get("start"), "end": tm.get("end"),
                          "n_segments": tm["n_segments"]}
        for cm in a.get("comment_mentions", []):
            cid = registry_lookup(cm["cigar_text"])
            if cid is not None:
                cbc.setdefault(str(cid), []).extend(cm["comments"])
        DB.video_attribution.update_one({"_id": a["_id"]}, {"$set": {
            "transcript_by_cigar": tbc, "comments_by_cigar": cbc, "mapped_at": _now()}})
        n_vids += 1
    total_linked = DB.cigar_name_map.count_documents({"cigar_id": {"$ne": None}})
    print(f"[cmt][map] {n_vids} videos, {n_mentions} mentions, {linked} linked; registry: "
          f"{total_linked}/{DB.cigar_name_map.estimated_document_count()} mappings resolved "
          f"({fb_linked} via embedding)", flush=True)
    return {}


def run_map_only():
    """Re-run MAP + AGGREGATE + report over existing extractions (no LLM). Use after adding the
    embedding fallback / editing overrides."""
    g = StateGraph(S)
    g.add_node("load_index", load_index)
    g.add_node("map", map_phase)
    g.add_node("aggregate", aggregate)
    g.add_node("report", report)
    g.set_entry_point("load_index")
    g.add_edge("load_index", "map")
    g.add_edge("map", "aggregate")
    g.add_edge("aggregate", "report")
    g.add_edge("report", END)
    return g.compile().invoke({}, {"recursion_limit": 50})


def aggregate(state: S) -> S:
    by_cigar = defaultdict(lambda: {"transcript": [], "comments": []})
    for a in DB.video_attribution.find({"transcript_by_cigar": {"$exists": True}}):
        meta = {"video_id": a["_id"], "title": a.get("title"), "url": a.get("url"),
                "upload_date": a.get("upload_date"), "channel": a.get("channel")}
        for cid, seg in (a.get("transcript_by_cigar") or {}).items():
            by_cigar[cid]["transcript"].append({**meta, **seg})
        for cid, cms in (a.get("comments_by_cigar") or {}).items():
            by_cigar[cid]["comments"].append({**meta, "comments": cms})
    keys = [(int(c) if c.lstrip("-").isdigit() else c) for c in by_cigar]
    ops = []
    for cid, c in by_cigar.items():
        key = int(cid) if cid.lstrip("-").isdigit() else cid
        ops.append(UpdateOne({"_id": key}, {"$set": {"commentary": {
            "transcript": c["transcript"], "comments": c["comments"],
            "n_videos": len({t["video_id"] for t in c["transcript"]})}}}))
    DB.cigars.update_many({"commentary": {"$exists": True}, "_id": {"$nin": keys}},
                          {"$unset": {"commentary": ""}})
    if ops:
        DB.cigars.bulk_write(ops, ordered=False)
    DB.cigars.create_index("commentary.n_videos")
    print(f"[cmt][aggregate] commentary on {len(ops)} cigars", flush=True)
    return {}


def report(state: S) -> S:
    n = DB.cigars.count_documents({"commentary.transcript.0": {"$exists": True}})
    print(f"[cmt] ===== REPORT ===== {n} cigars carry Cigars Daily commentary", flush=True)
    for d in DB.cigars.find({"commentary.transcript.0": {"$exists": True}}).sort(
            "commentary.n_videos", -1).limit(8):
        print(f"   {d.get('name')}: {d['commentary']['n_videos']} videos, "
              f"{len(d['commentary']['comments'])} comment-sets", flush=True)
    return {}


def _route(state: S) -> str:
    return "more" if state.get("_todo") else "map"


def build():
    g = StateGraph(S)
    g.add_node("load_index", load_index)
    g.add_node("extract", extract)
    g.add_node("map", map_phase)
    g.add_node("aggregate", aggregate)
    g.add_node("report", report)
    g.set_entry_point("load_index")
    g.add_edge("load_index", "extract")
    g.add_conditional_edges("extract", _route, {"more": "extract", "map": "map"})
    g.add_edge("map", "aggregate")
    g.add_edge("aggregate", "report")
    g.add_edge("report", END)
    return g.compile()


def run_once():
    return build().invoke({}, {"recursion_limit": 2000})


if __name__ == "__main__":
    run_once()
