"""VISION phase — VLM reads each post photo, RAGs the cigar against the 20k CA DB,
writes metadata + a grounded AI summary, and links the post to the real product.

Per batch (the model-server swaps once each way):
  1. VLM reads all images           (server → vision)
  2. embed identity strings         (server → embed)
  3. RAG match + store + SMOKES link (graph only)

Idempotent: posts carry vlm_done=true once processed. Runs only on posts that have a
photo (cigarscanner-social). Honest: if no confident DB match, ai_summary says so and
no SMOKES edge is asserted.
"""
from __future__ import annotations

import os

from graphsync.embedder import embed_texts
from graphsync.vision import vision_remote, identity_string
from graphsync.falkor_store import get_graph
from forum_etl import rag

MEDIA_DIRS = {
    "cigarscanner-social": "/home/deathstar/cigarscanner-social",
    "user": "/mnt/projects/dev/cigar-aficionado-db/uploads",
}
VISION_BATCH = int(os.environ.get("CA_VISION_BATCH", "40"))


def _media_path(source, image):
    d = MEDIA_DIRS.get(source)
    return os.path.join(d, image) if d else None


def _discover(graph, limit):
    # newest-first: enrich what sits at the top of the feed (what users actually see) before
    # draining the older backlog. The feed is ordered by ingested_at DESC, so this keeps the
    # visible head of the feed populated even while the long tail is still in the queue.
    return graph.query(
        "MATCH (p:Post) WHERE p.image IS NOT NULL AND coalesce(p.vlm_done,false)=false "
        "RETURN p.key, p.image, p.cigar_hint, p.text, p.source "
        "ORDER BY p.ingested_at DESC LIMIT $n",
        params={"n": limit}).result_set


def _collect(graph, ca_id, rel, label):
    return [r[0] for r in graph.query(
        f"MATCH (:Cigar {{ca_id:$id}})-[:{rel}]->(e:{label}) RETURN e.name",
        params={"id": ca_id}).result_set]


def cigar_profile(graph, ca_id: int) -> dict:
    """Grounded background of the cigar from our DB → STRUCTURED fields for clean display:
    name, type, origin, wrapper/binder/filler, rating, price, year, CA notes."""
    row = graph.query(
        "MATCH (c:Cigar {ca_id:$id}) "
        "RETURN c.name, c.vitola, c.ring_gauge, c.country_origin, c.score, "
        "c.price_usd, c.issue_date, c.tasting_note", params={"id": ca_id}).result_set
    if not row:
        return {}
    name, vitola, rg, origin, score, price, issue, note = row[0]
    wrap = _collect(graph, ca_id, "WRAPPER_REGION", "Region") + _collect(graph, ca_id, "WRAPPER_TYPE", "LeafType")
    binder = _collect(graph, ca_id, "BINDER_REGION", "Region")
    filler = _collect(graph, ca_id, "FILLER_REGION", "Region")

    typ = " · ".join([x for x in (vitola, f"{rg} ring gauge" if rg else None) if x])
    return {
        "prof_name": name,
        "prof_type": " · ".join([x for x in (typ, origin) if x]) or None,
        "prof_wrapper": "/".join(wrap) or None,
        "prof_binder": "/".join(binder) or None,
        "prof_filler": "/".join(filler) or None,
        "prof_rating": (f"CA {score}" if score is not None else None),
        "prof_year": (str(issue)[:4] if issue else None),
        "prof_price": (f"${price}" if price is not None else None),
        "prof_notes": (str(note).strip() if note else None),
    }


def _no_match_summary(meta: dict, cigar_hint: str | None) -> str:
    who = cigar_hint or meta.get("brand")
    if who:
        return f"{who} — not yet in our Cigar Aficionado database, so no rating or blend on file."
    return "Couldn't identify the cigar in this photo."


def run_once(limit: int = VISION_BATCH) -> int:
    graph = get_graph()
    rows = _discover(graph, limit)
    if not rows:
        return 0
    items = []
    for key, image, hint, text, source in rows:
        path = _media_path(source, image)
        if path and os.path.isfile(path):
            items.append({"key": key, "image": image, "path": path,
                          "hint": hint, "text": text})
    if not items:
        # nothing fetchable; mark them done so we don't re-scan forever
        for key, *_ in rows:
            graph.query("MATCH (p:Post {key:$k}) SET p.vlm_done=true", params={"k": key})
        return 0

    # 1) VLM read (one batch → server stays in vision mode)
    metas = vision_remote([it["path"] for it in items])
    by_img = {os.path.basename(m.get("image", "")): m for m in metas}

    # 2) identity strings + embed (server swaps to embed once)
    for it in items:
        it["meta"] = by_img.get(it["image"], {})
        it["identity"] = identity_string(it["meta"], it["hint"])
    vecs = embed_texts([it["identity"] for it in items])

    # 3) RAG match + store
    n = 0
    for it, vec in zip(items, vecs):
        match = rag.best_match(graph, it["identity"], vec)
        m = it["meta"]
        props = {"vlm_brand": m.get("brand"), "vlm_line": m.get("line"),
                 "vlm_setting": m.get("setting"), "vlm_wrapper": m.get("wrapper_shade"),
                 "vlm_done": True}
        # clear any prior profile/summary so re-processing never leaves stale fields
        clear = {k: None for k in ("ai_summary", "prof_name", "prof_type", "prof_wrapper",
                 "prof_binder", "prof_filler", "prof_rating", "prof_year", "prof_price", "prof_notes")}
        if match:
            props.update(cigar_profile(graph, match["ca_id"]))
        else:
            props["ai_summary"] = _no_match_summary(m, it["hint"])
        graph.query("MATCH (p:Post {key:$k}) SET p += $clear SET p += $props",
                    params={"k": it["key"], "clear": clear,
                            "props": {k: v for k, v in props.items() if v is not None}})
        if match:
            graph.query(
                "MATCH (p:Post {key:$k}),(c:Cigar {ca_id:$id}) MERGE (p)-[s:SMOKES]->(c) "
                "SET s.confidence=$sim, s.source=$src",
                params={"k": it["key"], "id": match["ca_id"],
                        "sim": match.get("similarity"), "src": match["source"]})
        n += 1
    print(f"[vision-etl] processed {n} posts ({sum(1 for it in items if it.get('meta',{}).get('brand'))} with a brand read)")
    return n


if __name__ == "__main__":
    print(f"[vision-etl] done: {run_once()} posts")
