"""Incremental sync daemon — keeps the serving layer fresh as ingestion writes into the
build-source graphs.

Each tick:
  1. posts delta  — new posts (ingested_at > watermark) + a trailing reconcile window (to
     catch late vlm/summary edits) → cigar_master.posts.  Cheap, runs every tick.
  2. cigars refresh — only when a cheap change-signature moved (new products / social posts /
     CA links / valid ratings): re-run master_doc + graph_layer (both idempotent, src_hash-skip,
     so only changed cigars rewrite/re-embed).

flock single-instance via run_sync_layer.sh. Idempotent + resumable (Mongo watermark/signature).

Run:  CA_EMBED_CLIENT=1 .venv/bin/python -m sync_layer.daemon
"""
from __future__ import annotations

import os
import time
import traceback
from datetime import datetime, timezone

from falkordb import FalkorDB
from pymongo import MongoClient

from sync_layer import posts as P
from master_doc import build_graph as master_build
from graph_layer import build_graph as graph_build

INTERVAL = int(os.environ.get("SYNC_LAYER_INTERVAL", "600"))
RECONCILE_N = int(os.environ.get("SYNC_RECONCILE_N", "500"))
DELTA_PAGE = int(os.environ.get("SYNC_DELTA_PAGE", "2000"))
CK_PORT = int(os.environ.get("CK_FALKOR_PORT", "6379"))
CS_PORT = int(os.environ.get("CS_FALKOR_PORT", "6385"))
MONGO_URI = os.environ.get("MONGO_URI", "mongodb://127.0.0.1:27017")


def _ck():
    return FalkorDB(host="127.0.0.1", port=CK_PORT).select_graph("cigar_knowledge")


def _cs():
    return FalkorDB(host="127.0.0.1", port=CS_PORT).select_graph("cigarscanner")


def _db():
    return MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)


def _log(msg):
    print(f"[{datetime.now(timezone.utc).isoformat()}] [sync] {msg}", flush=True)


def _state(db):
    return db.cigar_master.sync_state


# ---------------------------------------------------------------- posts delta
def posts_delta(db) -> int:
    ck = _ck()
    coll = db.cigar_master.posts
    st = _state(db)
    wm = (st.find_one({"_id": "posts_watermark"}) or {}).get("value", "")

    changed, max_wm = 0, wm
    # new posts (paginate by ingested_at to clear any backlog past the 10k cap)
    while True:
        batch = P.fetch(ck, "WHERE p.ingested_at > $wm", {"wm": max_wm},
                        order_desc=False, limit=DELTA_PAGE)
        if not batch:
            break
        changed += P.upsert(coll, batch)
        max_wm = max(d["ingested_at"] for d in batch if d.get("ingested_at"))
        if len(batch) < DELTA_PAGE:
            break
    # trailing reconcile — re-sync the most-recent posts so late vlm_done/ai_summary edits land
    recent = P.fetch(ck, "WHERE p.ingested_at IS NOT NULL", {}, order_desc=True, limit=RECONCILE_N)
    P.upsert(coll, recent)

    if max_wm and max_wm != wm:
        st.update_one({"_id": "posts_watermark"}, {"$set": {"value": max_wm}}, upsert=True)
    return changed


# ---------------------------------------------------------------- cigars refresh (gated)
def cigars_signature(db) -> list:
    cs = _cs()
    def one(g, q):
        return g.query(q).result_set[0][0]
    return [
        one(cs, "MATCH (p:Product) RETURN count(p)"),
        one(cs, "MATCH (:SocialPost) RETURN count(*)"),
        one(cs, "MATCH (p:Product) WHERE p.ca_id IS NOT NULL RETURN count(p)"),
        db.cigar_aficionado.ratings.count_documents({"_status": "valid"}),
    ]


def cigars_refresh(db) -> bool:
    st = _state(db)
    prev = (st.find_one({"_id": "cigars_signature"}) or {}).get("value")
    sig = cigars_signature(db)
    if sig == prev:
        return False
    _log(f"cigars signature changed {prev} → {sig}; rebuilding facts + graph")
    master_build.run_once()   # idempotent: only changed cigar docs rewrite
    graph_build.run_once()    # idempotent: only changed src_hash docs re-embed
    st.update_one({"_id": "cigars_signature"}, {"$set": {"value": sig}}, upsert=True)
    return True


# ---------------------------------------------------------------- loop
def tick():
    db = _db()
    n = posts_delta(db)
    refreshed = cigars_refresh(db)
    _log(f"tick done: +{n} posts synced, cigars_refresh={refreshed}")


def main():
    _log(f"sync daemon up, interval={INTERVAL}s reconcile={RECONCILE_N}")
    while True:
        try:
            tick()
        except Exception as e:
            _log(f"tick error: {e!r}\n{traceback.format_exc()}")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
