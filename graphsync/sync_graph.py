"""LangGraph spine: drain new/updated valid ratings from Mongo into the FalkorDB graph.

  discover_pending → embed_upsert → (loop until none left) → END

Idempotent + resumable + convergent:
  - work item = a `valid` Mongo doc whose `_graphed_at` is missing or older than its
    `_provenance.fetched_at` (so re-crawled records get re-embedded, nothing else does).
  - after a doc is upserted into FalkorDB its `_graphed_at` watermark is stamped on the
    Mongo doc (a $set — non-destructive), so it leaves the pending set and the loop converges.
  - safe to kill/re-run at any time; safe to run alongside the live crawl.

One invocation drains the whole current backlog in batches. The daemon (run_sync.sh)
re-invokes on an interval to pick up records the crawl produces over time.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import TypedDict

from langgraph.graph import StateGraph, END

from store.mongo import get_collection
from graphsync import embedder
from graphsync import falkor_store

BATCH_SIZE = int(os.environ.get("CA_GRAPH_BATCH", "32"))


def _pending_filter() -> dict:
    return {
        "_status": "valid",
        "$or": [
            {"_graphed_at": {"$exists": False}},
            {"$expr": {"$lt": ["$_graphed_at", "$_provenance.fetched_at"]}},
        ],
    }


class SyncState(TypedDict, total=False):
    pending: list[dict]
    processed: int
    rounds: int
    done: bool


def discover_pending(state: SyncState) -> SyncState:
    coll = get_collection()
    docs = list(coll.find(_pending_filter()).sort("_id", 1).limit(BATCH_SIZE))
    return {"pending": docs, "done": len(docs) == 0, "rounds": state.get("rounds", 0) + 1}


def embed_upsert(state: SyncState) -> SyncState:
    docs = state["pending"]
    coll = get_collection()
    graph = falkor_store.get_graph()
    falkor_store.ensure_schema(graph)

    texts = [embedder.build_document(d) for d in docs]
    vecs = embedder.embed_texts(texts)

    now = datetime.now(timezone.utc).isoformat()
    for doc, text, vec in zip(docs, texts, vecs):
        watermark = (doc.get("_provenance") or {}).get("fetched_at") or now
        falkor_store.upsert_cigar(graph, doc, text, vec, watermark)
        coll.update_one({"_id": doc["_id"]}, {"$set": {"_graphed_at": watermark}})

    done_total = state.get("processed", 0) + len(docs)
    print(f"[sync] round {state.get('rounds')}: +{len(docs)} → {done_total} graphed "
          f"(graph nodes={falkor_store.node_count(graph)})")
    return {"processed": done_total}


def _route(state: SyncState) -> str:
    return "done" if state.get("done") else "more"


def build_graph():
    g = StateGraph(SyncState)
    g.add_node("discover", discover_pending)
    g.add_node("embed_upsert", embed_upsert)
    g.set_entry_point("discover")
    g.add_conditional_edges("discover", _route, {"done": END, "more": "embed_upsert"})
    g.add_edge("embed_upsert", "discover")
    return g.compile()


def run_once() -> int:
    """Drain the current backlog. Returns number of records graphed this run."""
    app = build_graph()
    final = app.invoke({"processed": 0}, config={"recursion_limit": 1_000_000})
    return final.get("processed", 0)


if __name__ == "__main__":
    n = run_once()
    print(f"[sync] run complete: {n} record(s) graphed this pass")
