"""Read-only extractors over the two FalkorDB graphs and the raw Mongo crawl store.

All graph reads are SCOPED to a batch of ProductIds (`WHERE p.ProductId IN $ids`) so no
query does a global scan — that keeps each call bounded and avoids the timeouts a full
relationship sweep hits on a 3.9GB graph.
"""
from __future__ import annotations

import os
from collections import defaultdict

from falkordb import FalkorDB
from pymongo import MongoClient

CS_HOST = os.environ.get("CS_FALKOR_HOST", "127.0.0.1")
CS_PORT = int(os.environ.get("CS_FALKOR_PORT", "6385"))
CS_GRAPH = os.environ.get("CS_FALKOR_GRAPH", "cigarscanner")
CK_PORT = int(os.environ.get("CK_FALKOR_PORT", "6379"))
CK_GRAPH = os.environ.get("CK_FALKOR_GRAPH", "cigar_knowledge")
MONGO_URI = os.environ.get("MONGO_URI", "mongodb://127.0.0.1:27017")
IMG_BASE = "/csimg/"
IMG_ROOT = os.environ.get("CS_IMAGE_ROOT", "/mnt/projects/dev/cigarscanner-db/data/images")
QUERY_TIMEOUT_MS = int(os.environ.get("MASTER_QUERY_TIMEOUT_MS", "120000"))


def clean_local(local_path):
    """Scrub the NeptuneCigar.com watermark: `prodimgl` images are watermarked. Prefer the
    clean same-filename twin (`prodimgonowm` then `prodimgo`) when present on disk."""
    if not local_path or "/" not in local_path:
        return local_path
    folder, fn = local_path.split("/", 1)
    if folder in ("prodimgl", "prodimgo"):
        for clean in (f"prodimgonowm/{fn}", f"prodimgo/{fn}"):
            if os.path.exists(os.path.join(IMG_ROOT, clean)):
                return clean
    return local_path


def cs_graph():
    return FalkorDB(host=CS_HOST, port=CS_PORT).select_graph(CS_GRAPH)


def ck_graph():
    return FalkorDB(host=CS_HOST, port=CK_PORT).select_graph(CK_GRAPH)


def mongo():
    return MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)


def img_url(path):
    return (IMG_BASE + path) if path else None


def _q(g, cypher, params=None):
    return g.query(cypher, params or {}, timeout=QUERY_TIMEOUT_MS).result_set


# ---------------------------------------------------------------- product cursor
def product_id_batch(g, after: int, limit: int) -> list[int]:
    """Next `limit` ProductIds strictly greater than `after`, ordered — the resumable
    cursor that drives the spine."""
    rows = _q(g,
        "MATCH (p:Product) WHERE p.ProductId > $after "
        "RETURN p.ProductId ORDER BY p.ProductId LIMIT $lim",
        {"after": after, "lim": limit})
    return [r[0] for r in rows]


def product_count(g) -> int:
    return _q(g, "MATCH (p:Product) RETURN count(p)")[0][0]


# ---------------------------------------------------------------- line cursor (blend grain)
def line_id_batch(g, after: int, limit: int) -> list[int]:
    """Next `limit` distinct LineIds greater than `after` — the resumable blend cursor."""
    rows = _q(g,
        "MATCH (l:Line) WHERE l.LineId > $after "
        "RETURN DISTINCT l.LineId ORDER BY l.LineId LIMIT $lim",
        {"after": after, "lim": limit})
    return [r[0] for r in rows]


def line_count(g) -> int:
    return _q(g, "MATCH (l:Line) RETURN count(DISTINCT l.LineId)")[0][0]


def product_ids_for_lines(g, line_ids: list[int]) -> list[tuple]:
    """(ProductId, LineId) for every product in the given lines."""
    rows = _q(g,
        "MATCH (p:Product)-[:IN_LINE]->(l:Line) WHERE l.LineId IN $lids "
        "RETURN p.ProductId, l.LineId", {"lids": line_ids})
    return [(r[0], r[1]) for r in rows]


# ---------------------------------------------------------------- scoped extracts
def base_props(g, ids: list[int]) -> dict[int, dict]:
    rows = _q(g,
        "MATCH (p:Product) WHERE p.ProductId IN $ids "
        "RETURN p.ProductId, p.Name, p.Description, p.RingGauge, p.Length, "
        "p.SinglePriceMin, p.BoxPriceMin, p.AvgRating, p.RatingCount, p.source, "
        "p.ca_id, p.ca_score, p.ca_tasting_note", {"ids": ids})
    out = {}
    for r in rows:
        out[r[0]] = {
            "name": r[1], "description": r[2], "ring_gauge": r[3], "length": r[4],
            "price_single": r[5], "price_box": r[6], "avg_rating": r[7],
            "rating_count": r[8], "source": r[9],
            "ca_id": r[10], "ca_score": r[11], "ca_tasting_note": r[12],
        }
    return out


def _scalar_rel(g, ids, rel, label):
    """pid -> single related Name (brand/line/origin/wrapper/shade/strength/vitola)."""
    rows = _q(g,
        f"MATCH (p:Product)-[:{rel}]->(x:{label}) WHERE p.ProductId IN $ids "
        f"RETURN p.ProductId, x.Name", {"ids": ids})
    out = {}
    for pid, name in rows:
        out.setdefault(pid, name)
    return out


def relations(g, ids: list[int]) -> dict[int, dict]:
    specs = [
        ("brand", "MADE_BY", "Brand"), ("line", "IN_LINE", "Line"),
        ("origin", "FROM_ORIGIN", "Country"), ("wrapper", "HAS_WRAPPER", "Wrapper"),
        ("shade", "HAS_SHADE", "WrapperColor"), ("strength", "HAS_STRENGTH", "Strength"),
        ("vitola", "HAS_SHAPE", "Vitola"),
    ]
    out = defaultdict(dict)
    for key, rel, label in specs:
        for pid, name in _scalar_rel(g, ids, rel, label).items():
            out[pid][key] = name
    return out


def images(g, ids: list[int]) -> dict[int, list]:
    rows = _q(g,
        "MATCH (p:Product)-[:HAS_IMAGE]->(i:Image) "
        "WHERE p.ProductId IN $ids AND i.downloaded "  # only images actually on disk
        "OPTIONAL MATCH (i)-[:HAS_MOTIF]->(m:BandMotif) "
        "OPTIONAL MATCH (i)-[:HAS_BAND_COLOR]->(bc:BandColor) "
        "OPTIONAL MATCH (i)-[:IS_TYPE]->(it:ImageType) "
        "OPTIONAL MATCH (i)-[:READS_BAND]->(rb:Brand) "
        "WITH p, i, collect(DISTINCT m.name) AS motifs, "
        "  collect(DISTINCT bc.name) AS colors, collect(DISTINCT it.name) AS types, "
        "  count(DISTINCT rb) AS nrb "
        "RETURN p.ProductId, i.local_path, i.url, i.kind, i.downloaded, "
        "  motifs, colors, types, nrb", {"ids": ids})
    out = defaultdict(list)
    for r in rows:
        lp = clean_local(r[1])  # swap watermarked prodimgl → clean prodimgo/prodimgonowm twin
        if lp and lp.startswith("prodimgl/"):
            continue  # no clean twin available → drop rather than serve a watermarked image
        out[r[0]].append({
            "url": img_url(lp) or r[2], "local_path": lp, "kind": r[3],
            "downloaded": bool(r[4]),
            "vision": {"motifs": r[5] or [], "colors": r[6] or [],
                       "types": r[7] or [], "reads_band": bool(r[8])},
        })
    return out


def taste(g, ids: list[int]) -> dict[int, dict]:
    rows = _q(g,
        "MATCH (p:Product)-[t:TASTES_OF]->(fn:FlavorNote)-[:IN_FAMILY]->(f:FlavorFamily) "
        "WHERE p.ProductId IN $ids "
        "RETURN p.ProductId, fn.name, f.name, t.weight ORDER BY t.weight DESC",
        {"ids": ids})
    notes = defaultdict(list)
    radar = defaultdict(dict)
    for pid, note, fam, w in rows:
        notes[pid].append({"note": note, "family": fam, "weight": w})
        radar[pid][fam] = max(radar[pid].get(fam, 0), w or 0)
    out = {}
    for pid in notes:
        out[pid] = {"notes": notes[pid],
                    "radar": [{"family": f, "value": v} for f, v in radar[pid].items()]}
    return out


def social_posts(g, ids: list[int]) -> dict[int, list]:
    rows = _q(g,
        "MATCH (sp:SocialPost)-[:ABOUT]->(p:Product) WHERE p.ProductId IN $ids "
        "RETURN p.ProductId, sp.key, sp.author, sp.text, sp.image, sp.source, "
        "sp.posted_at ORDER BY sp.posted_at DESC", {"ids": ids})
    out = defaultdict(list)
    for r in rows:
        # social photos are bare filenames served from the /media mount
        # (cigarscanner-social/), NOT /csimg/ — keep them bare; the frontend prefixes /media/.
        out[r[0]].append({"key": r[1], "author": r[2], "text": r[3],
                          "image": r[4], "source": r[5], "posted_at": r[6]})
    return out


def forum(g, ids: list[int], per_product: int = 8) -> dict[int, list]:
    rows = _q(g,
        "MATCH (p:Product)-[:MADE_BY]->(:Brand)<-[:MENTIONS_BRAND]-(cp:CulturePost) "
        "WHERE p.ProductId IN $ids "
        "RETURN p.ProductId, cp.author, cp.text, cp.thread, cp.source", {"ids": ids})
    out = defaultdict(list)
    for r in rows:
        if len(out[r[0]]) >= per_product:
            continue
        out[r[0]].append({"author": r[1], "text": (r[2] or "")[:600],
                          "thread": r[3], "source": r[4]})
    return out


# ---------------------------------------------------------------- CA + comments
def linked_ca_ids(g) -> set[int]:
    rows = _q(g, "MATCH (p:Product) WHERE p.ca_id IS NOT NULL RETURN DISTINCT p.ca_id")
    return {r[0] for r in rows}


def ca_ratings_by_id(coll, ca_ids: list[int]) -> dict[int, dict]:
    """Richest raw CA review straight from the crawl store, keyed by ca_id (_id)."""
    out = {}
    for d in coll.find({"_id": {"$in": ca_ids}}):
        out[d["_id"]] = d
    return out


def valid_ca_id_batch(coll, after: int, limit: int) -> list[dict]:
    cur = coll.find({"_status": "valid", "_id": {"$gt": after}}).sort("_id", 1).limit(limit)
    return list(cur)


def unlinked_valid_ratings(coll, linked: set) -> list[dict]:
    """Every valid CA rating NOT linked to a catalog product — the CA-only population.
    Sourced from Mongo (not the graph), so today's freshly-crawled ratings and any still
    draining into the graph are all included."""
    out = []
    for d in coll.find({"_status": "valid"}):
        if d["_id"] not in linked:
            out.append(d)
    return out


def comments_index(coll) -> dict[str, list]:
    """post_comments keyed `cigarscanner-social:{id}`; index by both the full key and the
    numeric suffix so it matches whatever form SocialPost.key uses."""
    idx = {}
    for d in coll.find({}):
        key = str(d["_id"])
        cs = d.get("comments") or []
        idx[key] = cs
        if ":" in key:
            idx[key.split(":")[-1]] = cs
    return idx
