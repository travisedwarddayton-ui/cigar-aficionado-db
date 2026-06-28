"""Smoke: 3 real valid ratings → Qwen-4096 embed → FalkorDB upsert → vector search.

Validates the whole path on real data without committing to the full backfill.
Does NOT stamp _graphed_at (so it won't hide records from the real sync run).
"""
from __future__ import annotations

from store.mongo import get_collection
from graphsync import embedder, falkor_store


def main():
    coll = get_collection()
    docs = list(coll.find({"_status": "valid"}).sort("_id", 1).limit(3))
    assert docs, "no valid docs in Mongo"
    print(f"device = {embedder.pick_device()}")
    for d in docs:
        print(f"--- id {d['_id']}: {d.get('name')}")
        print(embedder.build_document(d)[:240].replace("\n", " | "))

    texts = [embedder.build_document(d) for d in docs]
    vecs = embedder.embed_texts(texts)
    print(f"embedded {len(vecs)} docs, dim={len(vecs[0])}")

    graph = falkor_store.get_graph()
    falkor_store.ensure_schema(graph)
    from datetime import datetime, timezone
    ts = datetime.now(timezone.utc).isoformat()
    for d, t, v in zip(docs, texts, vecs):
        falkor_store.upsert_cigar(graph, d, t, v, ts)
    print(f"graph Cigar nodes now: {falkor_store.node_count(graph)}")

    # vector search using the first doc's own vector — it should rank itself #1.
    hits = falkor_store.search(graph, vecs[0], k=3)
    print("nearest to doc[0]:")
    for ca_id, name, score in hits:
        print(f"  {ca_id}  {name}  cos_dist={score:.4f}")
    assert hits and hits[0][0] == int(docs[0]["_id"]), "self should rank first"
    print("SMOKE PASSED")


if __name__ == "__main__":
    main()
