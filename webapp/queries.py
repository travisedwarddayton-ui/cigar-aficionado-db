"""Read/write queries for the cigar app — served from the UNIFIED layer:
  - facts  : MongoDB `cigar_master` (cigars / posts / humidor)
  - vectors: FalkorDB `cigar` graph (4096-d embeddings, vector index)

Replaces the old `cigar_knowledge` FalkorDB graph. Cigars are addressed by CA rating id
(`ca_id`), retained inside each blend doc's variants/ratings; posts live in Mongo
(migrated from the graph); personal humidor lives in Mongo so it survives rebuilds.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

from falkordb import FalkorDB
from pymongo import MongoClient

MONGO_URI = os.environ.get("MONGO_URI", "mongodb://127.0.0.1:27017")
GRAPH_HOST = os.environ.get("CIGAR_GRAPH_HOST", "127.0.0.1")
GRAPH_PORT = int(os.environ.get("CIGAR_GRAPH_PORT", "6379"))
GRAPH_NAME = os.environ.get("CIGAR_GRAPH_NAME", "cigar")


def _db():
    return MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000).cigar_master


def _cigars():
    return _db().cigars


def _posts():
    return _db().posts


def _humidor():
    return _db().humidor


def _graph():
    return FalkorDB(host=GRAPH_HOST, port=GRAPH_PORT).select_graph(GRAPH_NAME)


# ── a cigar doc → its representative CA review (highest score) ───────────────────
def _rep_ca(doc) -> dict | None:
    ca = (doc.get("ratings") or {}).get("ca") or []
    ca = [c for c in ca if c.get("ca_id") is not None]
    return max(ca, key=lambda c: (c.get("score") or 0)) if ca else None


def _doc_by_ca(ca_id: int):
    return _cigars().find_one({"$or": [{"variants.ca_id": ca_id},
                                       {"ratings.ca.ca_id": ca_id}]})


def _card_from_doc(doc) -> dict:
    """CA-cigar-shaped browse/list item."""
    rep = _rep_ca(doc) or {}
    v0 = (doc.get("variants") or [{}])[0]
    return {"ca_id": rep.get("ca_id"), "name": doc.get("name"),
            "score": rep.get("score"), "vitola": rep.get("vitola") or v0.get("vitola"),
            "ring_gauge": v0.get("ring_gauge"),
            "price_usd": rep.get("price_usd") or v0.get("price_single"),
            "issue_date": rep.get("issue_date")}


# ── facets / browse (cigar catalogue) ───────────────────────────────────────────
def facets(top_brands: int = 40) -> dict:
    c = _cigars()
    def top(field, lim):
        rows = c.aggregate([{"$match": {field[1:]: {"$ne": None}}},
                            {"$group": {"_id": field, "n": {"$sum": 1}}},
                            {"$sort": {"n": -1}}, {"$limit": lim}])
        return [{"name": r["_id"], "n": r["n"]} for r in rows if r["_id"]]
    out = {"brand": top("$brand", top_brands), "origin": top("$origin", 100),
           "wrapper_region": top("$wrapper", 100), "wrapper_type": [],
           "filler_region": []}
    sc = list(c.aggregate([{"$unwind": "$ratings.ca"},
                           {"$group": {"_id": None, "mn": {"$min": "$ratings.ca.score"},
                                       "mx": {"$max": "$ratings.ca.score"}}}]))
    out["score_range"] = {"min": sc[0]["mn"], "max": sc[0]["mx"]} if sc else {"min": None, "max": None}
    out["total"] = c.estimated_document_count()
    return out


def browse(q="", brand=None, origin=None, wrapper_region=None, wrapper_type=None,
           filler_region=None, min_score=0, max_price=None,
           sort="score_desc", page=1, page_size=24) -> dict:
    flt: dict = {}
    if q:
        flt["name"] = {"$regex": q, "$options": "i"}
    if brand:
        flt["brand"] = brand
    if origin:
        flt["origin"] = origin
    if wrapper_region:
        flt["wrapper"] = wrapper_region
    if int(min_score) > 0:
        flt["ratings.ca.score"] = {"$gte": int(min_score)}
    c = _cigars()
    total = c.count_documents(flt)
    sort_key = {"score_desc": [("ca_score_sort", -1)], "score_asc": [("ca_score_sort", 1)],
                "name": [("name", 1)], "price_asc": [("variants.0.price_single", 1)],
                "price_desc": [("variants.0.price_single", -1)]}.get(sort, [("name", 1)])
    # ca_score_sort isn't a stored field; fall back to name ordering for score sorts but
    # rank the page in Python by representative score so the UI still gets best-first.
    cur = c.find(flt).skip((max(page, 1) - 1) * page_size).limit(page_size * 3 if "score" in sort else page_size)
    docs = list(cur)
    if "score" in sort:
        docs.sort(key=lambda d: (_rep_ca(d) or {}).get("score") or 0,
                  reverse=(sort == "score_desc"))
        docs = docs[:page_size]
    elif sort == "name":
        docs = sorted(docs, key=lambda d: d.get("name") or "")[:page_size]
    items = [_card_from_doc(d) for d in docs]
    if max_price is not None:
        items = [i for i in items if (i["price_usd"] or 0) <= float(max_price)]
    return {"total": total, "page": page, "page_size": page_size, "items": items}


def detail(ca_id: int) -> dict | None:
    doc = _doc_by_ca(ca_id)
    if not doc:
        return None
    ca = (doc.get("ratings") or {}).get("ca") or []
    rev = next((c for c in ca if c.get("ca_id") == ca_id), None) or _rep_ca(doc) or {}
    v0 = (doc.get("variants") or [{}])[0]
    d = {"ca_id": ca_id, "name": doc.get("name"), "score": rev.get("score"),
         "vitola": rev.get("vitola") or v0.get("vitola"), "ring_gauge": v0.get("ring_gauge"),
         "price_usd": rev.get("price_usd") or v0.get("price_single"),
         "issue_date": rev.get("issue_date"), "tasting_note": rev.get("tasting_note"),
         "url": rev.get("url"),
         "brand": ({"name": doc.get("brand"), "curated": False} if doc.get("brand") else None)}
    def _aslist(x):
        return x if isinstance(x, list) else ([x] if x else [])
    d["ingredients"] = {
        "origin": _aslist(rev.get("origin") or doc.get("origin")),
        "wrapper_region": _aslist(rev.get("wrapper") or doc.get("wrapper")),
        "wrapper_type": [], "binder_region": _aslist(rev.get("binder")),
        "binder_type": [], "filler_region": _aslist(rev.get("filler")),
    }
    d["similar"] = _similar_to_doc(doc, k=6)
    return d


def _similar_to_doc(doc, k=6) -> list[dict]:
    """Vector kNN over the cigar graph from this cigar's node; map neighbours to CA cards."""
    try:
        rows = _graph().query(
            "MATCH (s:Cigar {id:$id}) "
            "CALL db.idx.vector.queryNodes('Cigar','embedding',$k,s.embedding) "
            "YIELD node, score WHERE node.id <> $id "
            "RETURN node.id, score ORDER BY score LIMIT $lim",
            {"id": doc["_id"], "k": k + 3, "lim": k + 3}).result_set
    except Exception:
        return []
    out = []
    for nid, dist in rows:
        nd = _cigars().find_one({"_id": nid})
        if not nd:
            continue
        rep = _rep_ca(nd)
        if not rep:
            continue
        out.append({"ca_id": rep["ca_id"], "name": nd.get("name"),
                    "score": rep.get("score"), "dist": dist})
        if len(out) >= k:
            break
    return out


# ── culture feed (Mongo posts) ──────────────────────────────────────────────────
def _post_card(p: dict) -> dict:
    return {"key": p["_id"], "source": p.get("source"), "author": p.get("author"),
            "posted_at": p.get("posted_at"), "ingested_at": p.get("ingested_at"),
            "text": p.get("text"), "cigar_hint": p.get("cigar_hint"),
            "location": p.get("location"), "image": p.get("image"),
            "likes": p.get("likes"), "comment_count": p.get("comment_count"),
            "ai_summary": p.get("ai_summary"), "liked": bool(p.get("liked")),
            "video": p.get("video"), "poster": p.get("poster"),
            "media_type": p.get("media_type"),
            "smoked_id": (p.get("smoked") or {}).get("ca_id"),
            "smoked_name": (p.get("smoked") or {}).get("name"),
            "thread": p.get("thread"), "board": p.get("board"),
            "brands": p.get("brands") or []}


def feed(before: str | None = None, brand: str | None = None, limit: int = 25) -> list[dict]:
    flt: dict = {}
    if brand:
        flt["brands"] = brand
    if before:
        flt["ingested_at"] = {"$lt": before}
    cur = _posts().find(flt).sort("ingested_at", -1).limit(limit)
    return [_post_card(p) for p in cur]


def feed_since(after: str, limit: int = 50) -> list[dict]:
    cur = _posts().find({"ingested_at": {"$gt": after}}).sort("ingested_at", -1).limit(limit)
    return [_post_card(p) for p in cur]


def feed_count_since(after: str) -> int:
    return _posts().count_documents({"ingested_at": {"$gt": after}})


def post_detail(key: str) -> dict | None:
    p = _posts().find_one({"_id": key})
    if not p:
        return None
    d = {"key": key, "source": p.get("source"), "author": p.get("author"),
         "posted_at": p.get("posted_at"), "location": p.get("location"),
         "text": p.get("text"), "cigar_hint": p.get("cigar_hint"),
         "likes": p.get("likes"), "image": p.get("image"), "images": p.get("images"),
         "brands": p.get("brands") or []}
    sm = p.get("smoked")
    if sm and sm.get("ca_id") is not None:
        sd = _doc_by_ca(sm["ca_id"])
        rep = _rep_ca(sd) if sd else None
        d["smokes"] = {"ca_id": sm["ca_id"], "name": sm.get("name"),
                       "score": (rep or {}).get("score"),
                       "vitola": (rep or {}).get("vitola"),
                       "origin": (sd or {}).get("origin") if sd else None,
                       "price_usd": (rep or {}).get("price_usd")}
    else:
        d["smokes"] = None
    # products this post is about — neighbours of the smoked cigar (uses the graph's
    # existing embeddings; no live embed call, so it's fast and GPU-independent), else
    # fall back to the tagged brands' catalogue.
    d["related_products"] = _related_products(p, d["smokes"], k=6)
    # the tagged brands' catalogue
    bc = []
    if p.get("brands"):
        for nd in _cigars().find({"brand": {"$in": p["brands"]}}).limit(8):
            rep = _rep_ca(nd)
            if rep:
                bc.append({"ca_id": rep["ca_id"], "name": nd.get("name"), "score": rep.get("score")})
    d["brand_cigars"] = bc[:5]
    from forum_etl import comments
    d["comments"] = comments.get_comments(key)
    return d


def _product_card(nd, dist=None) -> dict | None:
    rep = _rep_ca(nd)
    if not rep:
        return None
    return {"ca_id": rep["ca_id"], "name": nd.get("name"), "score": rep.get("score"),
            "vitola": rep.get("vitola"), "origin": nd.get("origin"),
            "price_usd": rep.get("price_usd"), "dist": dist}


def _related_products(post: dict, smokes: dict | None, k=6) -> list[dict]:
    """No live embedding: if the post is matched to a real cigar, return that cigar's
    vector neighbours (existing graph embeddings); else the tagged brands' catalogue."""
    if smokes and smokes.get("ca_id") is not None:
        seed = _doc_by_ca(smokes["ca_id"])
        if seed:
            out = []
            for nid, dist in _knn_ids(seed["_id"], k):
                nd = _cigars().find_one({"_id": nid})
                card = _product_card(nd, dist) if nd else None
                if card:
                    out.append(card)
            if out:
                return out
    if post.get("brands"):
        out = []
        for nd in _cigars().find({"brand": {"$in": post["brands"]}}).limit(k * 2):
            card = _product_card(nd)
            if card:
                out.append(card)
        return out[:k]
    return []


def _knn_ids(node_id: str, k: int) -> list:
    try:
        return _graph().query(
            "MATCH (s:Cigar {id:$id}) "
            "CALL db.idx.vector.queryNodes('Cigar','embedding',$k,s.embedding) "
            "YIELD node, score WHERE node.id <> $id "
            "RETURN node.id, score ORDER BY score LIMIT $lim",
            {"id": node_id, "k": k + 4, "lim": k + 4}).result_set
    except Exception:
        return []


# ── user-created posts (upload / record) → Mongo ────────────────────────────────
def create_user_post(key, text, author, media_type, media, poster, ingested_at):
    doc = {"_id": key, "post_id": key, "source": "user", "author": author,
           "media_type": media_type, "ingested_at": ingested_at,
           "posted_at": ingested_at, "vlm_done": False, "liked": False,
           "text": text or None, "brands": [], "smoked": None}
    if media_type == "video":
        doc["video"] = media
        if poster:
            doc["poster"] = poster
            doc["image"] = poster
    else:
        doc["image"] = media
    _posts().replace_one({"_id": key}, doc, upsert=True)


# ── personal reactions (swipe-right "like/save") ────────────────────────────────
def like_post(key: str) -> dict:
    _posts().update_one({"_id": key}, {"$set": {"liked": True}})
    p = _posts().find_one({"_id": key}, {"smoked": 1})
    sm = (p or {}).get("smoked")
    if sm and sm.get("ca_id") is not None:
        humidor_upsert(sm["ca_id"], qty=1, source="swipe")
        return {"liked": True, "humidor_ca_id": sm["ca_id"]}
    return {"liked": True, "humidor_ca_id": None}


# ── personal humidor (Mongo, keyed by ca_id) ────────────────────────────────────
def humidor_list() -> list[dict]:
    out = []
    for h in _humidor().find({"user": "me"}).sort("name", 1):
        out.append({"ca_id": h["ca_id"], "name": h.get("name"), "score": h.get("score"),
                    "qty": h.get("qty"), "note": h.get("note"), "price": h.get("price"),
                    "vendor": h.get("vendor"), "location": h.get("location"),
                    "purchase_date": h.get("purchase_date")})
    return out


def humidor_upsert(ca_id: int, **fields) -> None:
    ca_id = int(ca_id)
    doc = _doc_by_ca(ca_id)
    rep = _rep_ca(doc) if doc else None
    base = {"user": "me", "ca_id": ca_id, "name": (doc or {}).get("name"),
            "score": (rep or {}).get("score")}
    base.update({k: v for k, v in fields.items() if v is not None})
    _humidor().update_one({"user": "me", "ca_id": ca_id}, {"$set": base}, upsert=True)


def humidor_remove(ca_id: int) -> None:
    _humidor().delete_one({"user": "me", "ca_id": int(ca_id)})
