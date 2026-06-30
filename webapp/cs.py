"""Read queries for the cigar app, served from the UNIFIED layer:
  - facts  : MongoDB `cigar_master.cigars` (one doc per unique cigar / blend)
  - vectors: FalkorDB `cigar` graph (4096-d Qwen embeddings, vector index)

Replaces the old per-SKU `cigarscanner` FalkorDB graph. The frontend addresses cigars by a
numeric id; we expose each catalog blend's representative variant `sku` (a real ProductId
retained in the Mongo doc) so the existing UI keeps working unchanged. Personal state
(humidor) lives in Mongo so it survives graph rebuilds.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone

from falkordb import FalkorDB
from pymongo import MongoClient

# wide-strip listing thumbnails (watermark-prone, low quality) to exclude from galleries
try:
    _WM = set(json.load(open(os.path.join(os.path.dirname(__file__), "wm_images.json"))))
except Exception:
    _WM = set()

MONGO_URI = os.environ.get("MONGO_URI", "mongodb://127.0.0.1:27017")
GRAPH_HOST = os.environ.get("CIGAR_GRAPH_HOST", "127.0.0.1")
GRAPH_PORT = int(os.environ.get("CIGAR_GRAPH_PORT", "6379"))
GRAPH_NAME = os.environ.get("CIGAR_GRAPH_NAME", "cigar")

FAMILY_COLOR = {
    "Sweet/Dessert": "#d98a8a", "Nutty": "#c79a5c", "Spice": "#cf6f4a",
    "Earth/Wood": "#9a8053", "Coffee/Roast": "#7a5638",
    "Floral/Citrus": "#c9b15a", "Barrel": "#9a6b4f",
}


def _db():
    return MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000).cigar_master


def _cigars():
    return _db().cigars


def _graph():
    return FalkorDB(host=GRAPH_HOST, port=GRAPH_PORT).select_graph(GRAPH_NAME)


# ---- a catalog blend is addressed by its representative variant sku (a real ProductId) ----
def _rep_sku(doc) -> int | None:
    for v in doc.get("variants") or []:
        if v.get("ca_id") is not None and v.get("sku") is not None:
            return v["sku"]
    for v in doc.get("variants") or []:
        if v.get("sku") is not None:
            return v["sku"]
    return None


def _doc_by_sku(sku: int):
    return _cigars().find_one({"variants.sku": sku})


def _img_rank(u: str) -> int:
    """Lower = better primary. Real product photos first; the band/hero ("wrapper") shot LAST
    so it never leads a card."""
    u = u or ""
    if "prodimgonowm" in u:        # cleanest: no watermark
        return 0
    if "/prodimgo/" in u:          # single-stick photo
        return 1
    if "/prodimgl/" in u:          # large pack/box shot
        return 2
    if "cigarlineimgoptsm" in u:   # small band/hero
        return 9
    if "cigarlineimgopt" in u:     # band/hero ("wrapper")
        return 8
    return 5


def _ordered_images(images) -> list:
    """De-duped image dicts ordered product-first, band last."""
    seen, items = set(), []
    for im in (images or []):
        u = im.get("url")
        if u and u not in seen and os.path.basename(u) not in _WM:
            seen.add(u)
            items.append(im)
    return sorted(items, key=lambda im: _img_rank(im.get("url") or ""))


def _gallery_urls(images) -> list:
    return [im["url"] for im in _ordered_images(images)]


def _primary_img(images):
    o = _ordered_images(images)
    return o[0]["url"] if o else None


def _card(doc) -> dict:
    ca = (doc.get("ratings") or {}).get("ca") or []
    scores = [c.get("score") for c in ca if isinstance(c.get("score"), (int, float))]
    users = (doc.get("ratings") or {}).get("users") or {}
    return {
        "id": _rep_sku(doc), "name": doc.get("name"), "brand": doc.get("brand"),
        "strength": doc.get("strength"), "img": _primary_img(doc.get("images")),
        "rating": users.get("avg"),
        "price": next((v.get("price_single") for v in (doc.get("variants") or [])
                       if v.get("price_single") is not None), None),
        "ca_score": max(scores) if scores else None,
    }


# ---------------------------------------------------------------- flavors
def flavor_wheel() -> dict:
    fams: dict[str, dict] = {}
    pipe = [
        {"$match": {"taste_profile.notes.0": {"$exists": True}}},
        {"$unwind": "$taste_profile.notes"},
        {"$group": {"_id": {"fam": "$taste_profile.notes.family",
                            "note": "$taste_profile.notes.note"}, "n": {"$sum": 1}}},
        {"$sort": {"n": -1}},
    ]
    for r in _cigars().aggregate(pipe):
        fam, note = r["_id"].get("fam"), r["_id"].get("note")
        if not fam or not note:
            continue
        fams.setdefault(fam, {"family": fam, "color": FAMILY_COLOR.get(fam, "#c9a35a"),
                              "notes": []})
        fams[fam]["notes"].append({"name": note, "n": r["n"]})
    return {"families": list(fams.values())}


def cigars_for_flavor(note: str, limit: int = 30) -> dict:
    cur = _cigars().find({"taste_profile.notes.note": note}).limit(limit)
    items = []
    for d in cur:
        w = next((n.get("weight") for n in d["taste_profile"]["notes"]
                  if n.get("note") == note), None)
        items.append({"id": _rep_sku(d), "name": d.get("name"), "brand": d.get("brand"),
                      "strength": d.get("strength"),
                      "img": _primary_img(d.get("images")), "weight": w})
    items = [i for i in items if i["id"] is not None]
    items.sort(key=lambda x: -(x["weight"] or 0))
    return {"note": note, "count": len(items), "items": items}


def cigars_for_family(family: str, limit: int = 40) -> dict:
    """All cigars whose tasting notes fall in a flavor FAMILY (the whole wheel section),
    ranked by total weight in that family."""
    c = _cigars()
    total = c.count_documents({"taste_profile.notes.family": family})
    items = []
    for d in c.find({"taste_profile.notes.family": family}).limit(limit * 3):
        w = sum(n.get("weight", 0) for n in d["taste_profile"]["notes"]
                if n.get("family") == family)
        items.append({"id": _rep_sku(d), "name": d.get("name"), "brand": d.get("brand"),
                      "strength": d.get("strength"),
                      "img": _primary_img(d.get("images")), "weight": w})
    items = [i for i in items if i["id"] is not None]
    items.sort(key=lambda x: -(x["weight"] or 0))
    return {"family": family, "count": total, "items": items[:limit]}


# ---------------------------------------------------------------- facets
_FACETS = [("brand", "$brand"), ("origin", "$origin"), ("wrapper", "$wrapper"),
           ("strength", "$strength")]


def facets(top: int = 30) -> dict:
    c = _cigars()
    out = {}
    for key, field in _FACETS:
        rows = c.aggregate([{"$match": {"kind": "catalog", field[1:]: {"$ne": None}}},
                            {"$group": {"_id": field, "n": {"$sum": 1}}},
                            {"$sort": {"n": -1}}, {"$limit": top}])
        out[key] = [{"name": r["_id"], "n": r["n"]} for r in rows if r["_id"]]
    rows = c.aggregate([{"$match": {"kind": "catalog"}}, {"$unwind": "$variants"},
                        {"$match": {"variants.vitola": {"$ne": None}}},
                        {"$group": {"_id": "$variants.vitola", "n": {"$sum": 1}}},
                        {"$sort": {"n": -1}}, {"$limit": top}])
    out["vitola"] = [{"name": r["_id"], "n": r["n"]} for r in rows if r["_id"]]
    return out


# ---------------------------------------------------------------- browse
def browse(q="", brand=None, origin=None, wrapper=None, strength=None,
           vitola=None, sort="rating", page=1, page_size=24) -> dict:
    flt = {"kind": "catalog"}
    if q:
        flt["name"] = {"$regex": q, "$options": "i"}
    if brand:
        flt["brand"] = brand
    if origin:
        flt["origin"] = origin
    if wrapper:
        flt["wrapper"] = wrapper
    if strength:
        flt["strength"] = strength
    if vitola:
        flt["variants.vitola"] = vitola
    c = _cigars()
    total = c.count_documents(flt)
    sort_key = {"rating": [("ratings.users.avg", -1)],
                "price_asc": [("variants.0.price_single", 1)],
                "price_desc": [("variants.0.price_single", -1)],
                "name": [("name", 1)],
                "ca": [("ratings.users.avg", -1)]}.get(sort, [("ratings.users.avg", -1)])
    cur = c.find(flt).sort(sort_key).skip((max(page, 1) - 1) * page_size).limit(page_size)
    items = [_card(d) for d in cur]
    items = [i for i in items if i["id"] is not None]
    return {"items": items, "total": total, "page": page}


# ---------------------------------------------------------------- feed
def feed(offset: int = 0, limit: int = 20) -> dict:
    """One card per catalog cigar that has community posts, newest post first."""
    pipe = [
        {"$match": {"kind": "catalog", "social_posts.0": {"$exists": True}}},
        {"$addFields": {"_latest": {"$max": "$social_posts.posted_at"}}},
        {"$sort": {"_latest": -1}}, {"$skip": offset}, {"$limit": limit},
    ]
    items = []
    for d in _cigars().aggregate(pipe):
        posts = sorted(d.get("social_posts", []), key=lambda p: p.get("posted_at") or "",
                       reverse=True)
        sp = posts[0] if posts else {}
        ca = (d.get("ratings") or {}).get("ca") or []
        scores = [c.get("score") for c in ca if isinstance(c.get("score"), (int, float))]
        users = (d.get("ratings") or {}).get("users") or {}
        v0 = (d.get("variants") or [{}])[0]
        items.append({
            "key": sp.get("key"), "author": sp.get("author"), "text": sp.get("text"),
            "image": sp.get("image"), "source": sp.get("source"),
            "posted_at": sp.get("posted_at"),
            "id": _rep_sku(d), "name": d.get("name"), "brand": d.get("brand"),
            "origin": d.get("origin"), "strength": d.get("strength"),
            "wrapper": d.get("wrapper"), "vitola": v0.get("vitola"),
            "ring_gauge": v0.get("ring_gauge"), "price": v0.get("price_single"),
            "rating": users.get("avg"), "rating_count": users.get("count"),
            "ca_score": max(scores) if scores else None,
            "flavors": [n["note"] for n in d.get("taste_profile", {}).get("notes", [])[:4]],
            "product_img": _primary_img(d.get("images")),
            "images": _gallery_urls(d.get("images")),  # ALL pics, product-first, band last
            "nposts": len(posts),
        })
    return {"items": [i for i in items if i["id"] is not None], "offset": offset,
            "count": len(items)}


# ---------------------------------------------------------------- humidor (Mongo state)
def _humidor():
    return _db().humidor


def humidor_list() -> dict:
    items = []
    for h in _humidor().find({"user": "me"}):
        d = _doc_by_sku(h["sku"])
        if d:
            items.append({"id": h["sku"], "name": d.get("name"), "brand": d.get("brand"),
                          "strength": d.get("strength"), "img": _primary_img(d.get("images"))})
    return {"items": items, "count": len(items)}


def humidor_add(pid: int) -> dict:
    _humidor().update_one({"user": "me", "sku": pid}, {"$set": {"user": "me", "sku": pid}},
                          upsert=True)
    return {"ok": True}


def humidor_remove(pid: int) -> dict:
    _humidor().delete_one({"user": "me", "sku": pid})
    return {"ok": True}


def in_humidor(pid: int) -> bool:
    return _humidor().count_documents({"user": "me", "sku": pid}) > 0


# ---------------------------------------------------------------- detail
def cigar_detail(pid: int) -> dict | None:
    d = _doc_by_sku(pid)
    if not d:
        return None
    ca = (d.get("ratings") or {}).get("ca") or []
    scores = [c.get("score") for c in ca if isinstance(c.get("score"), (int, float))]
    users = (d.get("ratings") or {}).get("users") or {}
    v0 = (d.get("variants") or [{}])[0]
    notes = d.get("taste_profile", {}).get("notes", [])
    # flavor radar = catalog tasting-note profile BLENDED with the flavor profile YouTube
    # reviewers describe (commentary.analytics.flavor, 0-100) — mean of available signals/family
    radar_src = d.get("taste_profile", {}).get("radar", [])
    _blend = {r["family"]: [r["value"]] for r in radar_src}
    for f in ((d.get("commentary") or {}).get("analytics") or {}).get("flavor", []):
        if (f.get("value") or 0) > 0:
            _blend.setdefault(f["family"], []).append(f["value"] / 100.0)
    radar_src = [{"family": fam, "value": sum(vs) / len(vs)} for fam, vs in _blend.items()]
    out = {
        "id": pid, "name": d.get("name"),
        "description": (v0.get("name") and next((v.get("name") for v in d["variants"]), None)),
        "brand": d.get("brand"), "line": None, "origin": d.get("origin"),
        "wrapper": d.get("wrapper"), "shade": None, "shade_rank": None,
        "strength": d.get("strength"), "strength_rank": None, "vitola": v0.get("vitola"),
        "ring_gauge": v0.get("ring_gauge"), "price": v0.get("price_single"),
        "rating": users.get("avg"), "rating_count": users.get("count"),
        "ca_rating": max(scores) if scores else None,
        "flavors": [{"note": n["note"], "family": n.get("family"), "weight": n.get("weight")}
                    for n in notes],
        "radar": [{"family": r["family"], "value": r["value"],
                   "color": FAMILY_COLOR.get(r["family"], "#c9a35a")} for r in radar_src],
        "images": [{"url": im.get("url"), "kind": im.get("kind"), "caption": None}
                   for im in _ordered_images(d.get("images"))],  # product-first, band last
        "variants": [{"vitola": v.get("vitola"), "ring_gauge": v.get("ring_gauge"),
                      "ca_score": v.get("ca_score"), "price": v.get("price_single")}
                     for v in d.get("variants", [])],
        "ca_reviews": [{"score": c.get("score"), "note": c.get("tasting_note"),
                        "issue": c.get("issue_date"), "publication": c.get("publication"),
                        "vitola": c.get("vitola")} for c in ca],
        "forum": [{"author": f.get("author"), "text": (f.get("text") or "")[:400],
                   "thread": f.get("thread")} for f in d.get("reviews", {}).get("forum", [])],
        "in_humidor": in_humidor(pid),
    }
    # Cigars Daily commentary (YouTube transcript segments + comments + discussion themes)
    cm = d.get("commentary") or {}
    # community sentiment analytic (distilled from forum + YouTube comments — replaces raw dump)
    if cm.get("analytics"):
        out["analytics"] = cm["analytics"]
    if cm.get("transcript") or cm.get("themes"):
        out["commentary"] = {
            "n_videos": cm.get("n_videos"),
            "themes": [{"label": t.get("label"), "summary": t.get("summary"), "n": t.get("n")}
                       for t in (cm.get("themes") or [])[:8]],
            "transcript": [{"title": t.get("title"), "url": t.get("url"),
                            "text": (t.get("text") or "")[:500]}
                           for t in (cm.get("transcript") or [])[:6]],
        }
    # vision (aggregate over this cigar's images)
    motifs, colors, types, verified = set(), set(), set(), False
    for im in d.get("images", []):
        vis = im.get("vision") or {}
        motifs.update(vis.get("motifs") or [])
        colors.update(vis.get("colors") or [])
        types.update(vis.get("types") or [])
        verified = verified or bool(vis.get("reads_band"))
    if motifs or colors or types:
        out["vision"] = {"motifs": list(motifs), "colors": list(colors),
                         "types": list(types), "photo_verified": verified}
    # similar — vector kNN over the cigar graph, mapped back to representative skus
    try:
        g = _graph()
        rows = g.query(
            "MATCH (s:Cigar {id:$id}) "
            "CALL db.idx.vector.queryNodes('Cigar','embedding',9,s.embedding) "
            "YIELD node, score WHERE node.id <> $id "
            "RETURN node.id, node.name, node.brand, score ORDER BY score LIMIT 8",
            {"id": d["_id"]}).result_set
        sims = []
        for nid, nname, nbrand, sc in rows:
            nd = _cigars().find_one({"_id": nid}, {"variants": 1, "images": 1})
            rep = _rep_sku(nd) if nd else None
            if rep is None:
                continue
            sims.append({"id": rep, "name": nname, "brand": nbrand,
                         "img": _primary_img((nd or {}).get("images")), "dist": sc})
        out["similar"] = sims
    except Exception:
        out["similar"] = []
    return out


def search(q: str, limit: int = 24) -> dict:
    """Global cigar search: exact name/brand text matches first, then SEMANTIC neighbours via
    the 4096-d cigar embeddings (when the embed service is up — degrades to text-only if not).
    Returns clickable cards (id = representative sku)."""
    q = (q or "").strip()
    if not q:
        return {"items": [], "semantic": False}
    c = _cigars()
    seen, items = set(), []

    def add(d, why):
        sku = _rep_sku(d)
        if sku is None or sku in seen:
            return
        seen.add(sku)
        ca = (d.get("ratings") or {}).get("ca") or []
        scores = [x.get("score") for x in ca if isinstance(x.get("score"), (int, float))]
        an = (d.get("commentary") or {}).get("analytics") or {}
        items.append({"id": sku, "name": d.get("name"), "brand": d.get("brand"),
                      "img": _primary_img(d.get("images")),
                      "ca_score": max(scores) if scores else None,
                      "sentiment": an.get("overall"), "match": why})

    rx = {"$regex": re.escape(q), "$options": "i"}
    for d in c.find({"kind": "catalog", "$or": [{"name": rx}, {"brand": rx}]}).limit(limit):
        add(d, "name")

    semantic = False
    if len(items) < limit:
        try:
            from graphsync import embedder
            vec = embedder.embed_texts([q])[0]
            rows = _graph().query(
                "CALL db.idx.vector.queryNodes('Cigar','embedding',$k,vecf32($v)) "
                "YIELD node, score RETURN node.id ORDER BY score LIMIT $k",
                {"v": vec, "k": limit * 2}).result_set
            semantic = True
            for (nid,) in rows:
                d = c.find_one({"_id": nid})
                if d:
                    add(d, "semantic")
                if len(items) >= limit:
                    break
        except Exception:
            pass
    return {"items": items[:limit], "semantic": semantic}


def _pct(vals, p):
    if not vals:
        return None
    s = sorted(vals)
    k = (len(s) - 1) * p / 100.0
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 2)


def flavor_demand() -> dict:
    """Flavor-DEMAND analytic per family: supply (# cigars), demand (community comment volume),
    sentiment, rating, price, intensity, and the most-discussed cigars. Family membership =
    catalog tasting notes OR the YouTube-derived flavor profile (analytics.flavor >= 40)."""
    c = _cigars()
    fam = {f: {"supply": 0, "demand": 0, "sent_sum": 0, "sent_n": 0, "ca_sum": 0, "ca_n": 0,
               "price_sum": 0, "price_n": 0, "inten_sum": 0.0, "prices": [], "top": []}
           for f in FAMILY_COLOR}
    cur = c.find({"$or": [{"taste_profile.notes.0": {"$exists": True}},
                          {"commentary.analytics.flavor.0": {"$exists": True}}]},
                 {"name": 1, "variants": 1, "taste_profile.notes": 1, "ratings": 1,
                  "commentary.analytics": 1})
    for d in cur:
        an = (d.get("commentary") or {}).get("analytics") or {}
        nc = an.get("n_comments", 0) or 0
        sent = an.get("overall")
        cas = [x.get("score") for x in (d.get("ratings", {}).get("ca") or [])
               if isinstance(x.get("score"), (int, float))]
        ca = max(cas) if cas else None
        price = next((v.get("price_single") for v in (d.get("variants") or [])
                      if v.get("price_single") is not None), None)
        members = {}
        for n in (d.get("taste_profile", {}).get("notes") or []):
            if n.get("family"):
                members[n["family"]] = max(members.get(n["family"], 0), n.get("weight", 0) or 0)
        for fl in (an.get("flavor") or []):
            if (fl.get("value") or 0) >= 40:
                members[fl["family"]] = max(members.get(fl["family"], 0), fl["value"] / 100.0)
        sku = _rep_sku(d)
        for f, inten in members.items():
            if f not in fam:
                continue
            x = fam[f]
            x["supply"] += 1
            x["demand"] += nc
            x["inten_sum"] += inten
            if sent is not None:
                x["sent_sum"] += sent
                x["sent_n"] += 1
            if ca is not None:
                x["ca_sum"] += ca
                x["ca_n"] += 1
            if price is not None:
                x["price_sum"] += price
                x["price_n"] += 1
                x["prices"].append(price)
            if sku is not None and nc > 0:
                x["top"].append((nc, d.get("name"), sku))
    out = []
    for f, x in fam.items():
        if not x["supply"]:
            continue
        x["top"].sort(reverse=True)
        out.append({
            "family": f, "color": FAMILY_COLOR.get(f, "#c9a35a"),
            "supply": x["supply"], "demand": x["demand"],
            "demand_per_cigar": round(x["demand"] / x["supply"], 1),
            "sentiment": round(x["sent_sum"] / x["sent_n"]) if x["sent_n"] else None,
            "ca": round(x["ca_sum"] / x["ca_n"], 1) if x["ca_n"] else None,
            "price": round(x["price_sum"] / x["price_n"], 2) if x["price_n"] else None,
            "price_med": _pct(x["prices"], 50), "price_lo": _pct(x["prices"], 25),
            "price_hi": _pct(x["prices"], 75),
            "intensity": round(x["inten_sum"] / x["supply"], 2),
            "top": [{"name": n, "id": s, "comments": cc} for cc, n, s in x["top"][:6]]})
    out.sort(key=lambda r: -r["demand"])
    tot_cig = c.count_documents({"$or": [{"taste_profile.notes.0": {"$exists": True}},
                                         {"commentary.analytics.flavor.0": {"$exists": True}}]})
    return {"families": out, "total_cigars": tot_cig,
            "total_demand": sum(r["demand"] for r in out)}


def refresh_flavor_demand() -> dict:
    """Recompute the flavor-interest snapshot and cache it (run hourly by cron)."""
    data = flavor_demand()
    data["built_at"] = datetime.now(timezone.utc).isoformat()
    _db().analytics_cache.replace_one(
        {"_id": "flavor_demand"}, {"_id": "flavor_demand", "data": data}, upsert=True)
    return data


def flavor_demand_cached() -> dict:
    """Serve the cached snapshot (fast); compute+cache on cold start."""
    doc = _db().analytics_cache.find_one({"_id": "flavor_demand"})
    if doc and doc.get("data"):
        return doc["data"]
    return refresh_flavor_demand()


def _conf(supply):
    return "high" if supply >= 50 else "medium" if supply >= 20 else "low"


def _value_picks(limit=10):
    """Specific cigars that are LOVED (sentiment) but priced BELOW the median of loved cigars —
    honest 'value play' candidates to promote."""
    import statistics
    c = _cigars()
    rows = []
    for d in c.find({"commentary.analytics.overall": {"$gte": 78},
                     "variants.price_single": {"$ne": None}},
                    {"name": 1, "variants": 1, "ratings": 1, "commentary.analytics": 1,
                     "taste_profile.notes": 1}):
        an = d["commentary"]["analytics"]
        if (an.get("n_comments") or 0) < 8:
            continue
        price = next((v.get("price_single") for v in d["variants"]
                      if v.get("price_single") is not None), None)
        sku = _rep_sku(d)
        if price is None or sku is None:
            continue
        cas = [x.get("score") for x in (d.get("ratings", {}).get("ca") or [])
               if isinstance(x.get("score"), (int, float))]
        fams = [n["family"] for n in (d.get("taste_profile", {}).get("notes") or [])
                if n.get("family")]
        rows.append({"id": sku, "name": d.get("name"), "sentiment": an["overall"],
                     "price": round(price, 2), "ca": max(cas) if cas else None,
                     "n": an.get("n_comments"), "family": fams[0] if fams else None})
    if not rows:
        return []
    medp = statistics.median([r["price"] for r in rows])
    val = [r for r in rows if r["price"] <= medp]
    val.sort(key=lambda r: (-r["sentiment"], r["price"]))
    for r in val:
        r["below"] = round(medp, 2)
    return val[:limit]


def prescriptive() -> dict:
    """Curation recommendations derived (transparently) from the descriptive metrics:
    EXPAND under-served high-appetite well-loved flavors, EASE saturated ones, VALUE picks,
    QUALITY RISK flavors. Each carries its basis + a confidence keyed to sample size."""
    import statistics
    fd = flavor_demand()
    fams = fd["families"]
    if not fams:
        return {"expand": [], "ease": [], "value": [], "risk": [], "built_at": fd.get("built_at")}
    med_sup = statistics.median([f["supply"] for f in fams])
    med_dpc = statistics.median([f["demand_per_cigar"] for f in fams])
    expand, ease, risk = [], [], []
    for f in fams:
        m = {"interest_per_cigar": f["demand_per_cigar"], "assortment": f["supply"],
             "sentiment": f["sentiment"], "ca": f["ca"], "price_med": f["price_med"]}
        sent = f["sentiment"] or 0
        if f["demand_per_cigar"] > med_dpc and f["supply"] < med_sup and sent >= 70:
            expand.append({
                "family": f["family"], "color": f["color"],
                "score": round(f["demand_per_cigar"] * sent / max(f["supply"], 1), 1),
                "confidence": _conf(f["supply"]), "metrics": m,
                "reason": (f"High appetite ({f['demand_per_cigar']} comments/cigar) but only "
                           f"{f['supply']} cigars carry it, and reception is strong "
                           f"(sentiment {f['sentiment']}, CA {f['ca']}). Under-served niche."),
                "proof": f["top"][:3]})
        elif f["supply"] > med_sup and f["demand_per_cigar"] < med_dpc:
            ease.append({
                "family": f["family"], "color": f["color"], "metrics": m,
                "reason": (f"{f['supply']} cigars already offer it but per-cigar discussion is "
                           f"low ({f['demand_per_cigar']}) — crowded, hard to stand out.")})
        if sent and sent < 70:
            risk.append({
                "family": f["family"], "color": f["color"], "metrics": m,
                "reason": (f"Discussed ({f['demand']} comments) but reception is lukewarm "
                           f"(sentiment {f['sentiment']}) — quality/expectation risk.")})
    expand.sort(key=lambda x: -x["score"])
    return {"expand": expand, "ease": ease, "risk": risk,
            "value": _value_picks(), "built_at": fd.get("built_at")}


def refresh_prescriptive() -> dict:
    data = prescriptive()
    _db().analytics_cache.replace_one(
        {"_id": "prescriptive"}, {"_id": "prescriptive", "data": data}, upsert=True)
    return data


def prescriptive_cached() -> dict:
    doc = _db().analytics_cache.find_one({"_id": "prescriptive"})
    if doc and doc.get("data"):
        return doc["data"]
    return refresh_prescriptive()
