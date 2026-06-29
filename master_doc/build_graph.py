"""LangGraph spine that builds ONE document per unique cigar (blend = line+wrapper) into
Mongo `cigar_master.cigars`.

  load_indexes → discover_lines → assemble_catalog ─(loop until none)─┐
                                                                       ↓
                                  build_ca_only_blends → report → END

- Catalog blends: structural identity (LineId, wrapper); sizes become `variants`; CA reviews
  roll up via each variant's linked product. Swept by an ordered LineId cursor (resumable).
- CA-only blends: every valid CA rating NOT linked to a product, clustered GLOBALLY by
  derived (stripped-name, wrapper) into one doc per unique CA cigar — so today's freshly
  downloaded ratings are all included (sourced from Mongo, not the graph).

Idempotent (src_hash skip), resumable (cursor), fails closed (zero catalog blends → abort).

Run:  .venv/bin/python -m master_doc.build_graph
"""
from __future__ import annotations

import os
from collections import defaultdict
from datetime import datetime, timezone
from typing import TypedDict

from langgraph.graph import StateGraph, END

from master_doc import sources, assemble, store, blendkey

LINE_BATCH = int(os.environ.get("MASTER_LINE_BATCH", "300"))


class S(TypedDict, total=False):
    _lines: list
    after_line: int
    linked: set
    comment_idx: dict
    ratings_lookup: dict
    catalog_written: int
    catalog_skipped: int
    ca_written: int
    ca_skipped: int
    rounds: int
    built_at: str


def load_indexes(state: S) -> S:
    cs = sources.cs_graph()
    m = sources.mongo()
    ratings = m["cigar_aficionado"]["ratings"]
    comments = m["cigar_aficionado"]["post_comments"]
    linked = sources.linked_ca_ids(cs)
    ratings_lookup = sources.ca_ratings_by_id(ratings, list(linked)) if linked else {}
    comment_idx = sources.comments_index(comments)
    print(f"[master] indexes: {sources.line_count(cs)} lines, "
          f"{len(linked)} CA-linked, {len(comment_idx)} comment keys", flush=True)
    return {"linked": linked, "comment_idx": comment_idx, "ratings_lookup": ratings_lookup,
            "after_line": -1, "catalog_written": 0, "catalog_skipped": 0,
            "ca_written": 0, "ca_skipped": 0, "rounds": 0,
            "built_at": datetime.now(timezone.utc).isoformat()}


def discover_lines(state: S) -> S:
    cs = sources.cs_graph()
    lines = sources.line_id_batch(cs, state["after_line"], LINE_BATCH)
    return {"_lines": lines, "rounds": state.get("rounds", 0) + 1}


def assemble_catalog(state: S) -> S:
    lines = state["_lines"]
    cs = sources.cs_graph()
    coll = store.get_collection()
    pid_line = sources.product_ids_for_lines(cs, lines)
    ids = [p for p, _ in pid_line]
    line_of = {p: l for p, l in pid_line}

    base = sources.base_props(cs, ids)
    rels = sources.relations(cs, ids)
    imgs = sources.images(cs, ids)
    tprofile = sources.taste(cs, ids)
    posts = sources.social_posts(cs, ids)
    frm = sources.forum(cs, ids)
    per_pid = {p: {"images": imgs.get(p, []), "taste": tprofile.get(p),
                   "posts": posts.get(p, []), "forum": frm.get(p, [])} for p in ids}

    # group products into blends keyed (line_id, wrapper)
    groups = defaultdict(list)
    for pid in ids:
        b, r = base.get(pid, {}), rels.get(pid, {})
        wrapper = r.get("wrapper")
        variant = {"pid": pid, "name": b.get("name"), "vitola": r.get("vitola"),
                   "ring_gauge": b.get("ring_gauge"), "length": b.get("length"),
                   "price_single": b.get("price_single"), "price_box": b.get("price_box"),
                   "user_avg": b.get("avg_rating"), "user_count": b.get("rating_count"),
                   "ca_id": b.get("ca_id"), "ca_score": b.get("ca_score"),
                   "origin": r.get("origin"), "strength": r.get("strength")}
        groups[(line_of[pid], wrapper)].append(variant)

    docs = [assemble.catalog_blend_doc(lid, wrap, variants, per_pid,
                                       state["ratings_lookup"], state["comment_idx"],
                                       state["built_at"])
            for (lid, wrap), variants in groups.items()]
    written, skipped = store.upsert_many(coll, docs)
    tw = state["catalog_written"] + written
    ts = state["catalog_skipped"] + skipped
    print(f"[master] catalog round {state['rounds']}: {len(groups)} blends from "
          f"{len(ids)} products  (+{written}w/{skipped}s, total {tw}w/{ts}s, "
          f"line>{lines[-1]})", flush=True)
    return {"after_line": lines[-1], "catalog_written": tw, "catalog_skipped": ts}


def build_ca_only_blends(state: S) -> S:
    m = sources.mongo()
    ratings = m["cigar_aficionado"]["ratings"]
    coll = store.get_collection()
    unlinked = sources.unlinked_valid_ratings(ratings, state["linked"])
    # global clustering by derived (stripped-name, wrapper)
    clusters = defaultdict(list)
    for r in unlinked:
        key = blendkey.ca_blend_key(r.get("name"), r.get("wrapper"))
        clusters[key].append(r)
    docs = []
    for (basekey, wrapkey), rs in clusters.items():
        bid = blendkey.ca_blend_id(rs[0].get("name"), rs[0].get("wrapper"))
        docs.append(assemble.ca_blend_doc(bid, rs, state["built_at"]))
    # de-dup any id collisions (different raw names slugging equal) by merging
    by_id = {}
    for d in docs:
        by_id.setdefault(d["_id"], d)
    written, skipped = 0, 0
    batch = list(by_id.values())
    for i in range(0, len(batch), 1000):
        w, s = store.upsert_many(coll, batch[i:i + 1000])
        written += w
        skipped += s
    print(f"[master] ca_only: {len(unlinked)} unlinked ratings → {len(batch)} unique "
          f"CA cigars (+{written}w/{skipped}s)", flush=True)
    return {"ca_written": written, "ca_skipped": skipped}


def report(state: S) -> S:
    coll = store.get_collection()
    cat = coll.count_documents({"kind": "catalog"})
    ca = coll.count_documents({"kind": "ca_only"})
    cat_ca = coll.count_documents({"kind": "catalog", "ratings.ca.0": {"$exists": True}})
    cat_img = coll.count_documents({"kind": "catalog", "images.0": {"$exists": True}})
    multi = coll.count_documents({"variants.1": {"$exists": True}})
    print("[master] ===== REPORT =====", flush=True)
    print(f"  catalog cigars : {cat}  (with CA review: {cat_ca}, with image: {cat_img})", flush=True)
    print(f"  ca_only cigars : {ca}", flush=True)
    print(f"  multi-size     : {multi}", flush=True)
    print(f"  TOTAL unique   : {cat + ca}", flush=True)
    if cat == 0:
        raise RuntimeError("master build produced zero catalog cigars — aborting")
    return {}


def _route(state: S) -> str:
    return "more" if state.get("_lines") else "ca_only"


def build():
    g = StateGraph(S)
    g.add_node("load_indexes", load_indexes)
    g.add_node("discover_lines", discover_lines)
    g.add_node("assemble_catalog", assemble_catalog)
    g.add_node("build_ca_only", build_ca_only_blends)
    g.add_node("report", report)
    g.set_entry_point("load_indexes")
    g.add_edge("load_indexes", "discover_lines")
    g.add_conditional_edges("discover_lines", _route,
                            {"more": "assemble_catalog", "ca_only": "build_ca_only"})
    g.add_edge("assemble_catalog", "discover_lines")
    g.add_edge("build_ca_only", "report")
    g.add_edge("report", END)
    return g.compile()


def run_once():
    return build().invoke({}, {"recursion_limit": 200})


if __name__ == "__main__":
    run_once()
