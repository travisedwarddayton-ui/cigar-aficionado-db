"""LangGraph spine: project Mongo `cigar_master.cigars` into the SINGLE unified `cigar`
FalkorDB graph — one :Cigar node per unique cigar with a 4096-d embedding + facet edges,
linked to Mongo by `Cigar.id == _id`.

  ensure_schema → discover → embed_upsert ─(loop until none)─→ report → END

Idempotent (MERGE by id; re-embeds only docs whose Mongo src_hash changed), resumable
(ordered _id cursor). Embeddings come from the shared GPU embed service (CA_EMBED_CLIENT=1);
pause vision_loop during a bulk run so the service stays resident on the embedder.

Run:  CA_EMBED_CLIENT=1 .venv/bin/python -m graph_layer.build_graph
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import TypedDict

from falkordb import FalkorDB
from langgraph.graph import StateGraph, END

from graphsync import embedder
from store import mongo as _m  # noqa: F401  (ensures pymongo import path)
from pymongo import MongoClient

GRAPH_HOST = os.environ.get("CIGAR_GRAPH_HOST", "127.0.0.1")
GRAPH_PORT = int(os.environ.get("CIGAR_GRAPH_PORT", "6379"))
GRAPH_NAME = os.environ.get("CIGAR_GRAPH_NAME", "cigar")
MONGO_URI = os.environ.get("MONGO_URI", "mongodb://127.0.0.1:27017")
BATCH = int(os.environ.get("CIGAR_GRAPH_BATCH", "200"))
EMBED_DIM = embedder.EMBED_DIM  # 4096


def _graph():
    return FalkorDB(host=GRAPH_HOST, port=GRAPH_PORT).select_graph(GRAPH_NAME)


def _cigars():
    return MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000).cigar_master.cigars


RAW_DOC_CAP = int(os.environ.get("CIGAR_RAW_CAP", "8000"))


def embed_text(doc: dict) -> str:
    """The FULL raw document for one cigar — identity + every piece of merged source data
    (Neptune meta, CA reviews, forum, community posts/comments, Cigars Daily commentary). This
    is what gets 4096-d embedded and stored back on the Mongo doc as `raw_document`."""
    p = []
    nm = " ".join(x for x in (doc.get("brand"), doc.get("name")) if x).strip()
    if nm:
        p.append(nm + ".")
    for f, lbl in (("wrapper", "Wrapper"), ("origin", "Origin"), ("strength", "Strength")):
        if doc.get(f):
            p.append(f"{lbl}: {doc[f]}.")
    sizes = list(dict.fromkeys(v.get("vitola") for v in (doc.get("variants") or []) if v.get("vitola")))
    if sizes:
        p.append("Sizes: " + ", ".join(sizes) + ".")
    meta = doc.get("meta") or {}
    if meta.get("description"):
        p.append(str(meta["description"]))
    notes = [n.get("note") for n in (doc.get("taste_profile") or {}).get("notes", []) if n.get("note")]
    if notes:
        p.append("Flavors: " + ", ".join(notes) + ".")
    for c in (doc.get("ratings") or {}).get("ca", []):
        if c.get("tasting_note"):
            p.append(f"Cigar Aficionado ({c.get('score')}): {c['tasting_note']}")
    for f in (doc.get("reviews") or {}).get("forum", []):
        if f.get("text"):
            p.append("Forum: " + f["text"][:300])
    for s in (doc.get("social_posts") or [])[:10]:
        if s.get("text"):
            p.append("Community: " + s["text"][:200])
    for c in (doc.get("comments") or [])[:10]:
        if c.get("text"):
            p.append("Comment: " + c["text"][:200])
    cm = doc.get("commentary") or {}
    for t in cm.get("transcript", []):
        if t.get("text"):
            p.append(f"Cigars Daily — {t.get('title')}: {t['text']}")
    for cs in cm.get("comments", []):
        for c in (cs.get("comments") or [])[:5]:
            if c.get("text"):
                p.append("Viewer: " + c["text"][:200])
    themes = [th.get("label") for th in cm.get("themes", []) if th.get("label")]
    if themes:
        p.append("Discussion themes: " + "; ".join(themes[:8]))
    return ("\n".join(p) or (doc.get("name") or "cigar"))[:RAW_DOC_CAP]


def _node_props(doc: dict) -> dict:
    ca = (doc.get("ratings") or {}).get("ca") or []
    scores = [c.get("score") for c in ca if isinstance(c.get("score"), (int, float))]
    return {
        "id": doc["_id"], "name": doc.get("name"), "brand": doc.get("brand"),
        "wrapper": doc.get("wrapper"), "origin": doc.get("origin"),
        "strength": doc.get("strength"), "kind": doc.get("kind"),
        "line_id": doc.get("line_id"),
        "ca_score_max": max(scores) if scores else None,
        "ca_score_avg": round(sum(scores) / len(scores), 1) if scores else None,
        "n_variants": len(doc.get("variants") or []),
        "n_ca": len(ca), "n_images": len(doc.get("images") or []),
        "src_hash": (doc.get("provenance") or {}).get("src_hash"),
    }


class S(TypedDict, total=False):
    _docs: list
    after_id: str
    processed: int
    skipped: int
    rounds: int
    ts: str


def ensure_schema(state: S) -> S:
    g = _graph()
    stmts = [
        f"CREATE VECTOR INDEX FOR (c:Cigar) ON (c.embedding) "
        f"OPTIONS {{dimension:{EMBED_DIM}, similarityFunction:'cosine'}}",
        "CREATE INDEX FOR (c:Cigar) ON (c.id)",
        "CREATE INDEX FOR (b:Brand) ON (b.name)",
        "CREATE INDEX FOR (w:Wrapper) ON (w.name)",
        "CREATE INDEX FOR (o:Origin) ON (o.name)",
        "CREATE INDEX FOR (s:Strength) ON (s.name)",
        "CREATE INDEX FOR (v:Vitola) ON (v.name)",
        "CREATE INDEX FOR (f:FlavorNote) ON (f.name)",
    ]
    for s in stmts:
        try:
            g.query(s)
        except Exception as e:
            if "already indexed" not in str(e) and "already exists" not in str(e).lower():
                raise
    print(f"[graph] schema ready on {GRAPH_NAME}:{GRAPH_PORT} (dim={EMBED_DIM})", flush=True)
    return {"after_id": "", "processed": 0, "skipped": 0, "rounds": 0,
            "ts": datetime.now(timezone.utc).isoformat()}


def discover(state: S) -> S:
    docs = list(_cigars().find({"_id": {"$gt": state["after_id"]}}).sort("_id", 1).limit(BATCH))
    return {"_docs": docs, "rounds": state.get("rounds", 0) + 1}


def _existing_hashes(g, ids):
    rows = g.query("UNWIND $ids AS i MATCH (c:Cigar {id:i}) RETURN c.id, c.src_hash",
                   {"ids": ids}).result_set
    return {r[0]: r[1] for r in rows}


def embed_upsert(state: S) -> S:
    docs = state["_docs"]
    g = _graph()
    if os.environ.get("CIGAR_FORCE_REEMBED") == "1":
        fresh = docs  # final full-raw embedding: re-embed everything regardless of src_hash
    else:
        have = _existing_hashes(g, [d["_id"] for d in docs])
        fresh = [d for d in docs if have.get(d["_id"]) != (d.get("provenance") or {}).get("src_hash")]
    skipped = len(docs) - len(fresh)

    if fresh:
        raw_docs = [embed_text(d) for d in fresh]   # full raw document per cigar
        vecs = embedder.embed_texts(raw_docs, batch_size=8)  # small batch: raw_docs are long
        rows, mongo_ops = [], []
        from pymongo import UpdateOne
        for d, raw, v in zip(fresh, raw_docs, vecs):
            rows.append({
                "id": d["_id"], "props": _node_props(d), "vec": v,
                "brand": d.get("brand"), "wrapper": d.get("wrapper"),
                "origin": d.get("origin"), "strength": d.get("strength"),
                "vitolas": sorted({x.get("vitola") for x in (d.get("variants") or []) if x.get("vitola")}),
                "flavors": [n.get("note") for n in (d.get("taste_profile") or {}).get("notes", [])[:8] if n.get("note")],
            })
            # store the raw document + its 4096-d embedding back on the Mongo cigar doc
            mongo_ops.append(UpdateOne({"_id": d["_id"]},
                {"$set": {"raw_document": raw, "embedding": v, "embedding_dim": EMBED_DIM}}))
        g.query("UNWIND $rows AS r MERGE (c:Cigar {id:r.id}) "
                "SET c += r.props, c.embedding = vecf32(r.vec)", {"rows": rows})
        if mongo_ops:
            _cigars().bulk_write(mongo_ops, ordered=False)
        for key, lbl, rel in [("brand", "Brand", "MADE_BY"), ("wrapper", "Wrapper", "HAS_WRAPPER"),
                              ("origin", "Origin", "FROM_ORIGIN"), ("strength", "Strength", "HAS_STRENGTH")]:
            g.query(f"UNWIND $rows AS r WITH r WHERE r.{key} IS NOT NULL "
                    f"MATCH (c:Cigar {{id:r.id}}) MERGE (x:{lbl} {{name:r.{key}}}) "
                    f"MERGE (c)-[:{rel}]->(x)", {"rows": rows})
        g.query("UNWIND $rows AS r UNWIND r.vitolas AS v MATCH (c:Cigar {id:r.id}) "
                "MERGE (x:Vitola {name:v}) MERGE (c)-[:HAS_SIZE]->(x)", {"rows": rows})
        g.query("UNWIND $rows AS r UNWIND r.flavors AS f MATCH (c:Cigar {id:r.id}) "
                "MERGE (x:FlavorNote {name:f}) MERGE (c)-[:TASTES_OF]->(x)", {"rows": rows})

    proc = state["processed"] + len(fresh)
    skip = state["skipped"] + skipped
    print(f"[graph] round {state['rounds']}: +{len(fresh)} embedded / {skipped} unchanged "
          f"(total {proc}/{skip}, id>{docs[-1]['_id']})", flush=True)
    return {"after_id": docs[-1]["_id"], "processed": proc, "skipped": skip}


def report(state: S) -> S:
    g = _graph()
    n = g.query("MATCH (c:Cigar) RETURN count(c)").result_set[0][0]
    emb = g.query("MATCH (c:Cigar) WHERE c.embedding IS NOT NULL RETURN count(c)").result_set[0][0]
    mongo_n = _cigars().estimated_document_count()
    print("[graph] ===== REPORT =====", flush=True)
    print(f"  Cigar nodes     : {n}", flush=True)
    print(f"  with embedding  : {emb}", flush=True)
    print(f"  Mongo docs      : {mongo_n}", flush=True)
    for lbl in ("Brand", "Wrapper", "Origin", "Strength", "Vitola", "FlavorNote"):
        c = g.query(f"MATCH (x:{lbl}) RETURN count(x)").result_set[0][0]
        print(f"  {lbl:11} : {c}", flush=True)
    if n == 0:
        raise RuntimeError("graph build produced zero Cigar nodes — aborting")
    return {}


def _route(state: S) -> str:
    return "more" if state.get("_docs") else "done"


def build():
    g = StateGraph(S)
    g.add_node("ensure_schema", ensure_schema)
    g.add_node("discover", discover)
    g.add_node("embed_upsert", embed_upsert)
    g.add_node("report", report)
    g.set_entry_point("ensure_schema")
    g.add_edge("ensure_schema", "discover")
    g.add_conditional_edges("discover", _route, {"more": "embed_upsert", "done": "report"})
    g.add_edge("embed_upsert", "discover")
    g.add_edge("report", END)
    return g.compile()


def run_once():
    return build().invoke({}, {"recursion_limit": 300})


if __name__ == "__main__":
    run_once()
