"""Backfill: explode every already-graphed cigar's raw blends into the canonical
Region/LeafType taxonomy. Idempotent + resumable (skips nodes already at TAXO_VERSION).

CPU/string + graph MERGE only — no embedding, no GPU, safe to run while the embedder
daemon and crawl are live. Raw (:Leaf)/(:Origin) edges are left intact (provenance).
"""
from __future__ import annotations

import os
from collections import Counter

from store.mongo import get_collection
from graphsync import falkor_store

UNMAPPED_LOG = "scratch/taxonomy_unmapped.log"


def main():
    coll = get_collection()
    graph = falkor_store.get_graph()
    falkor_store.ensure_schema(graph)

    done = {
        row[0] for row in graph.query(
            "MATCH (c:Cigar) WHERE c.normalized_taxo=$v RETURN c.ca_id",
            params={"v": falkor_store.TAXO_VERSION},
        ).result_set
    }
    # only cigars that are actually in the graph yet
    graphed = {
        row[0] for row in graph.query("MATCH (c:Cigar) RETURN c.ca_id").result_set
    }
    print(f"graph has {len(graphed)} cigars; {len(done)} already normalized (v{falkor_store.TAXO_VERSION})")

    unmapped = Counter()
    n = 0
    for doc in coll.find({"_status": "valid"}):
        cid = int(doc["_id"])
        if cid not in graphed or cid in done:
            continue
        for u in falkor_store.normalize_cigar(graph, doc):
            unmapped[u] += 1
        n += 1
        if n % 500 == 0:
            print(f"  normalized {n} ...")

    if unmapped:
        os.makedirs("scratch", exist_ok=True)
        with open(UNMAPPED_LOG, "w") as f:
            for tok, cnt in unmapped.most_common():
                f.write(f"{cnt}\t{tok}\n")

    print(f"\nnormalized {n} cigar(s) this run")
    print(f"unmapped tokens: {sum(unmapped.values())} occurrences, "
          f"{len(unmapped)} distinct"
          + (f" -> {UNMAPPED_LOG}" if unmapped else ""))
    # graph shape after
    for label in ("Region", "LeafType"):
        c = graph.query(f"MATCH (n:{label}) RETURN count(n)").result_set[0][0]
        print(f"  {label} nodes: {c}")


if __name__ == "__main__":
    main()
