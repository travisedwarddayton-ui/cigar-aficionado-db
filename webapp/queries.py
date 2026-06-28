"""Read/write queries for the personal cigar app, over the FalkorDB cigar_knowledge graph.

All cigar facts + the exploded ingredient taxonomy (Region/LeafType/Brand) come from the
shared graph built by graphsync. The personal humidor lives as (:Owned) nodes in the same
graph (single-user, local app).
"""
from __future__ import annotations

from graphsync.falkor_store import get_graph

# facet key -> (relationship, target label)
FACET_RELS = {
    "brand": ("MADE_BY", "Brand"),
    "origin": ("ORIGIN_REGION", "Region"),
    "wrapper_region": ("WRAPPER_REGION", "Region"),
    "wrapper_type": ("WRAPPER_TYPE", "LeafType"),
    "filler_region": ("FILLER_REGION", "Region"),
}

SORTS = {
    "score_desc": "c.score DESC, c.name ASC",
    "score_asc": "c.score ASC, c.name ASC",
    "name": "c.name ASC",
    "price_asc": "c.price_usd ASC",
    "price_desc": "c.price_usd DESC",
    "year_desc": "c.issue_date DESC",
}

_CIGAR_COLS = (
    "c.ca_id AS ca_id, c.name AS name, c.score AS score, c.vitola AS vitola, "
    "c.ring_gauge AS ring_gauge, c.price_usd AS price_usd, c.issue_date AS issue_date"
)


def _rows(res):
    """Turn a FalkorDB result into list[dict] keyed by the RETURN aliases."""
    hdr = [h[1] if isinstance(h, (list, tuple)) else h for h in res.header]
    return [dict(zip(hdr, row)) for row in res.result_set]


def facets(top_brands: int = 40) -> dict:
    g = get_graph()
    out: dict = {}
    for key, (rel, label) in FACET_RELS.items():
        limit = top_brands if key == "brand" else 100
        # Brand facet: only curated marcas (heuristic first-token fallbacks aren't real brands)
        where = "WHERE e.curated = true " if key == "brand" else ""
        res = g.query(
            f"MATCH (:Cigar)-[:{rel}]->(e:{label}) {where}"
            f"RETURN e.name AS name, count(*) AS n ORDER BY n DESC LIMIT {limit}"
        )
        out[key] = _rows(res)
    sc = g.query("MATCH (c:Cigar) WHERE c.score IS NOT NULL "
                 "RETURN min(c.score), max(c.score)").result_set[0]
    out["score_range"] = {"min": sc[0], "max": sc[1]}
    out["total"] = g.query("MATCH (c:Cigar) RETURN count(c)").result_set[0][0]
    return out


def browse(q="", brand=None, origin=None, wrapper_region=None, wrapper_type=None,
           filler_region=None, min_score=0, max_price=None,
           sort="score_desc", page=1, page_size=24) -> dict:
    g = get_graph()
    matches = ["MATCH (c:Cigar)"]
    params: dict = {}
    facet_args = {"brand": brand, "origin": origin, "wrapper_region": wrapper_region,
                  "wrapper_type": wrapper_type, "filler_region": filler_region}
    for key, val in facet_args.items():
        if val:
            rel, label = FACET_RELS[key]
            matches.append(f"MATCH (c)-[:{rel}]->(:{label} {{name:${key}}})")
            params[key] = val

    where = ["c.score >= $min_score"]
    params["min_score"] = int(min_score)
    if q:
        where.append("toUpper(c.name) CONTAINS toUpper($q)")
        params["q"] = q
    if max_price is not None:
        where.append("c.price_usd <= $max_price")
        params["max_price"] = float(max_price)

    body = "\n".join(matches) + "\nWHERE " + " AND ".join(where)
    total = g.query(f"{body}\nRETURN count(DISTINCT c) AS n", params=params).result_set[0][0]

    order = SORTS.get(sort, SORTS["score_desc"])
    params["skip"] = (max(page, 1) - 1) * page_size
    params["lim"] = page_size
    res = g.query(
        f"{body}\nWITH DISTINCT c\nRETURN {_CIGAR_COLS}\n"
        f"ORDER BY {order}\nSKIP $skip LIMIT $lim", params=params)
    return {"total": total, "page": page, "page_size": page_size, "items": _rows(res)}


def _collect(g, ca_id, rel, label):
    res = g.query(f"MATCH (:Cigar {{ca_id:$id}})-[:{rel}]->(e:{label}) RETURN e.name",
                  params={"id": ca_id})
    return [r[0] for r in res.result_set]


def detail(ca_id: int) -> dict | None:
    g = get_graph()
    res = g.query(f"MATCH (c:Cigar {{ca_id:$id}}) RETURN {_CIGAR_COLS}, "
                  "c.tasting_note AS tasting_note, c.url AS url", params={"id": ca_id})
    rows = _rows(res)
    if not rows:
        return None
    d = rows[0]
    br = g.query("MATCH (:Cigar {ca_id:$id})-[:MADE_BY]->(b:Brand) "
                 "RETURN b.name, b.curated", params={"id": ca_id}).result_set
    d["brand"] = ({"name": br[0][0], "curated": br[0][1]} if br else None)
    d["ingredients"] = {
        "origin": _collect(g, ca_id, "ORIGIN_REGION", "Region"),
        "wrapper_region": _collect(g, ca_id, "WRAPPER_REGION", "Region"),
        "wrapper_type": _collect(g, ca_id, "WRAPPER_TYPE", "LeafType"),
        "binder_region": _collect(g, ca_id, "BINDER_REGION", "Region"),
        "binder_type": _collect(g, ca_id, "BINDER_TYPE", "LeafType"),
        "filler_region": _collect(g, ca_id, "FILLER_REGION", "Region"),
    }
    sim = g.query(
        "MATCH (c:Cigar {ca_id:$id}) "
        "CALL db.idx.vector.queryNodes('Cigar','embedding',7,c.embedding) "
        "YIELD node, score WHERE node.ca_id <> $id "
        "RETURN node.ca_id AS ca_id, node.name AS name, node.score AS score, "
        "score AS dist ORDER BY dist LIMIT 6", params={"id": ca_id})
    d["similar"] = _rows(sim)
    return d


# ── culture feed (Reddit-style, product-anchored, ingestion-recency) ─────────────
_FEED_TAIL = (
    "OPTIONAL MATCH (p)-[:IN_THREAD]->(t:Thread) "
    "OPTIONAL MATCH (p)-[:SMOKES]->(sc:Cigar) "
    "OPTIONAL MATCH (p)-[:MENTIONS]->(b:Brand) "
    "RETURN p.key AS key, p.source AS source, p.author AS author, "
    "p.posted_at AS posted_at, p.ingested_at AS ingested_at, p.text AS text, "
    "p.cigar_hint AS cigar_hint, p.location AS location, p.image AS image, "
    "p.likes AS likes, p.comment_count AS comment_count, p.ai_summary AS ai_summary, "
    "p.prof_name AS prof_name, p.prof_type AS prof_type, p.prof_wrapper AS prof_wrapper, "
    "p.prof_binder AS prof_binder, p.prof_filler AS prof_filler, p.prof_rating AS prof_rating, "
    "p.prof_year AS prof_year, p.prof_price AS prof_price, p.prof_notes AS prof_notes, "
    "sc.ca_id AS smoked_id, sc.name AS smoked_name, "
    "t.title AS thread, t.board AS board, "
    "collect(DISTINCT b.name) AS brands ORDER BY ingested_at DESC"
)


def post_detail(key: str) -> dict | None:
    """A post + the real CA products it connects to (via its OWN embedding) + facts."""
    g = get_graph()
    res = g.query(
        "MATCH (p:Post {key:$k}) "
        "OPTIONAL MATCH (p)-[:MENTIONS]->(b:Brand) "
        "RETURN p.key AS key, p.source AS source, p.author AS author, "
        "p.posted_at AS posted_at, p.location AS location, p.text AS text, "
        "p.cigar_hint AS cigar_hint, p.likes AS likes, p.image AS image, "
        "p.images AS images, collect(DISTINCT b.name) AS brands", params={"k": key})
    rows = _rows(res)
    if not rows:
        return None
    d = rows[0]
    # the actual cigar being smoked (persistent SMOKES edge to a CA product)
    sm = g.query(
        "MATCH (p:Post {key:$k})-[:SMOKES]->(c:Cigar) "
        "RETURN c.ca_id AS ca_id, c.name AS name, c.score AS score, c.vitola AS vitola, "
        "c.country_origin AS origin, c.price_usd AS price_usd LIMIT 1", params={"k": key})
    sm_rows = _rows(sm)
    d["smokes"] = sm_rows[0] if sm_rows else None
    # products this post is semantically about (post embedding -> nearest CA cigars)
    rel = g.query(
        "MATCH (p:Post {key:$k}) WHERE p.embedding IS NOT NULL "
        "CALL db.idx.vector.queryNodes('Cigar','embedding',6,p.embedding) "
        "YIELD node, score RETURN node.ca_id AS ca_id, node.name AS name, "
        "node.score AS score, node.vitola AS vitola, node.country_origin AS origin, "
        "node.price_usd AS price_usd, score AS dist ORDER BY dist", params={"k": key})
    d["related_products"] = _rows(rel)
    # the tagged brand's own CA catalogue (product history)
    bc = g.query(
        "MATCH (p:Post {key:$k})-[:MENTIONS]->(:Brand)<-[:MADE_BY]-(c:Cigar) "
        "RETURN DISTINCT c.ca_id AS ca_id, c.name AS name, c.score AS score "
        "ORDER BY c.score DESC LIMIT 5", params={"k": key})
    d["brand_cigars"] = _rows(bc)
    # user comments (Mongo) — also shows whether they've been folded into the embedding yet
    from forum_etl import comments
    d["comments"] = comments.get_comments(key)
    return d


def feed(before: str | None = None, brand: str | None = None, limit: int = 25) -> list[dict]:
    """Most-recently-INGESTED posts first (so new data surfaces). Cursor = `before` ingested_at."""
    g = get_graph()
    match = "MATCH (p:Post) "
    params: dict = {"lim": limit}
    if brand:
        match += "MATCH (p)-[:MENTIONS]->(:Brand {name:$brand}) "
        params["brand"] = brand
    where = []
    if before:
        where.append("p.ingested_at < $before")
        params["before"] = before
    wc = ("WHERE " + " AND ".join(where) + " ") if where else ""
    res = g.query(f"{match}{wc}WITH p ORDER BY p.ingested_at DESC LIMIT $lim {_FEED_TAIL}",
                  params=params)
    return _rows(res)


def feed_since(after: str, limit: int = 50) -> list[dict]:
    """Posts ingested AFTER the given cursor (for the live 'N new posts' pill)."""
    g = get_graph()
    res = g.query(
        f"MATCH (p:Post) WHERE p.ingested_at > $after "
        f"WITH p ORDER BY p.ingested_at DESC LIMIT $lim {_FEED_TAIL}",
        params={"after": after, "lim": limit})
    return _rows(res)


def feed_count_since(after: str) -> int:
    g = get_graph()
    return g.query("MATCH (p:Post) WHERE p.ingested_at > $after RETURN count(p)",
                   params={"after": after}).result_set[0][0]


# ── personal humidor (single-user, (:Owned)-[:OF]->(:Cigar)) ─────────────────────
def humidor_list() -> list[dict]:
    g = get_graph()
    res = g.query(
        "MATCH (o:Owned)-[:OF]->(c:Cigar) "
        "RETURN c.ca_id AS ca_id, c.name AS name, c.score AS score, "
        "o.qty AS qty, o.note AS note, o.price AS price, o.vendor AS vendor, "
        "o.location AS location, o.purchase_date AS purchase_date "
        "ORDER BY c.name")
    return _rows(res)


def humidor_upsert(ca_id: int, **fields) -> None:
    g = get_graph()
    props = {k: v for k, v in fields.items() if v is not None}
    g.query(
        "MATCH (c:Cigar {ca_id:$id}) MERGE (o:Owned)-[:OF]->(c) SET o += $props",
        params={"id": int(ca_id), "props": props})


def humidor_remove(ca_id: int) -> None:
    g = get_graph()
    g.query("MATCH (o:Owned)-[:OF]->(c:Cigar {ca_id:$id}) DETACH DELETE o",
            params={"id": int(ca_id)})
