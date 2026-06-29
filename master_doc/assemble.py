"""Fold scoped extracts into ONE document per unique cigar (a blend = line+wrapper, with
sizes as variants). See MASTER_DOC_DESIGN.md.

Pure functions. Every field traces to a source the extractors returned; absent data is an
explicit empty/None, never a guess.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter

from master_doc import blendkey

GRAPH_PORTS = {"cigarscanner": 6385, "cigar_knowledge": 6379}


def _ca_review(rating: dict) -> dict:
    return {
        "ca_id": rating.get("_id"),
        "score": rating.get("score"),
        "tasting_note": rating.get("tasting_note"),
        "issue_date": rating.get("issue_date"),
        "publication": rating.get("publication"),
        "url": rating.get("url"),
        "vitola": rating.get("vitola"),
        "price_usd": rating.get("price_usd"),
        "origin": rating.get("country_origin"),
        "wrapper": rating.get("wrapper"),
        "binder": rating.get("binder"),
        "filler": rating.get("filler"),
    }


def _src_hash(doc: dict) -> str:
    body = {k: v for k, v in doc.items() if k != "provenance"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _mode(vals):
    vals = [v for v in vals if v not in (None, "")]
    return Counter(vals).most_common(1)[0][0] if vals else None


def _agg_users(variants):
    pairs = [(v.get("user_avg"), v.get("user_count")) for v in variants
             if v.get("user_avg") is not None]
    if not pairs:
        return {"avg": None, "count": None}
    wsum = sum((a * (c or 1)) for a, c in pairs)
    n = sum((c or 1) for a, c in pairs)
    return {"avg": round(wsum / n, 2) if n else None,
            "count": sum((c or 0) for _, c in pairs)}


def _merge_images(img_lists):
    seen, out = set(), []
    for lst in img_lists:
        for im in lst or []:
            k = im.get("local_path") or im.get("url")
            if k and k not in seen:
                seen.add(k)
                out.append(im)
    return out


def _merge_taste(taste_objs):
    notes, radar = {}, {}
    for t in taste_objs:
        for nrec in (t or {}).get("notes", []):
            key = nrec["note"]
            if key not in notes or (nrec.get("weight") or 0) > (notes[key].get("weight") or 0):
                notes[key] = nrec
            fam, w = nrec.get("family"), nrec.get("weight") or 0
            if fam:
                radar[fam] = max(radar.get(fam, 0), w)
    return {"notes": sorted(notes.values(), key=lambda x: -(x.get("weight") or 0)),
            "radar": [{"family": f, "value": v} for f, v in radar.items()]}


def _merge_list(lists, key, cap=None):
    seen, out = set(), []
    for lst in lists:
        for it in lst or []:
            k = key(it)
            if k not in seen:
                seen.add(k)
                out.append(it)
    return out[:cap] if cap else out


def catalog_blend_doc(line_id, wrapper, variants, per_pid, ratings_lookup,
                      comment_idx, built_at) -> dict:
    """variants: list of per-product dicts. per_pid: pid -> {images,taste,posts,forum}."""
    names = [v["name"] for v in variants if v.get("name")]
    name = blendkey.common_prefix_name(names)
    brand = (name.split()[0] if name else None)

    ca_ids = [v["ca_id"] for v in variants if v.get("ca_id") is not None]
    ca_reviews, seen_ca = [], set()
    for cid in ca_ids:
        r = ratings_lookup.get(cid)
        if r and cid not in seen_ca:
            seen_ca.add(cid)
            ca_reviews.append(_ca_review(r))

    img_lists = [per_pid.get(v["pid"], {}).get("images", []) for v in variants]
    taste_objs = [per_pid.get(v["pid"], {}).get("taste") for v in variants]
    post_lists = [per_pid.get(v["pid"], {}).get("posts", []) for v in variants]
    forum_lists = [per_pid.get(v["pid"], {}).get("forum", []) for v in variants]
    posts = _merge_list(post_lists, lambda p: p.get("key"))
    comments = []
    for sp in posts:
        for variant in (str(sp.get("key")), str(sp.get("key")).split(":")[-1]):
            for c in comment_idx.get(variant, []):
                comments.append({"text": c.get("text"), "author": c.get("author"),
                                 "ts": c.get("ts"), "on_post": sp.get("key")})

    doc = {
        "_id": blendkey.catalog_blend_id(line_id, wrapper),
        "kind": "catalog",
        "line_id": line_id,
        "name": name,
        "brand": brand,
        "wrapper": wrapper,
        "origin": _mode(v.get("origin") for v in variants),
        "strength": _mode(v.get("strength") for v in variants),
        "variants": [{
            "sku": v["pid"], "name": v.get("name"), "vitola": v.get("vitola"),
            "ring_gauge": v.get("ring_gauge"), "length": v.get("length"),
            "price_single": v.get("price_single"), "price_box": v.get("price_box"),
            "user_rating": {"avg": v.get("user_avg"), "count": v.get("user_count")},
            "ca_id": v.get("ca_id"), "ca_score": v.get("ca_score"),
        } for v in variants],
        "ratings": {"ca": ca_reviews, "users": _agg_users(variants)},
        "taste_profile": _merge_taste(taste_objs),
        "images": _merge_images(img_lists),
        "reviews": {
            "ca_notes": [c["tasting_note"] for c in ca_reviews if c.get("tasting_note")],
            "forum": _merge_list(forum_lists, lambda f: (f.get("thread"), (f.get("text") or "")[:80]), cap=10),
        },
        "social_posts": posts,
        "comments": comments,
    }
    sources = ["cigarscanner"]
    if posts:
        sources.append("cigarscanner:social")
    if doc["reviews"]["forum"]:
        sources.append("cigargeeks")
    if ca_reviews:
        sources.append("cigar_aficionado")
    if comments:
        sources.append("post_comments")
    doc["provenance"] = {
        "sources": sources, "built_at": built_at, "graph_ports": GRAPH_PORTS,
        "n_variants": len(variants), "n_ca": len(ca_reviews),
        "identity": "structural:(LineId,wrapper)",
        "ca_match": {"linked": bool(ca_reviews),
                     "method": "embedding-knn (entity_resolution.py)" if ca_reviews else None},
        "src_hash": None,
    }
    doc["provenance"]["src_hash"] = _src_hash(doc)
    return doc


def ca_blend_doc(blend_id, ratings, built_at) -> dict:
    """A unique CA-rated cigar with no matched catalog product. `ratings` = the cluster of
    raw CA `ratings` docs sharing the derived (base-name, wrapper) identity."""
    names = [r.get("name") for r in ratings if r.get("name")]
    bases = [blendkey.ca_blend_base(n) or n for n in names]
    name = blendkey.common_prefix_name(bases) or (bases[0] if bases else None)
    brand = (name.split()[0] if name else None)
    wrapper = _mode(r.get("wrapper") for r in ratings)
    ca_reviews = [_ca_review(r) for r in ratings]
    doc = {
        "_id": blend_id,
        "kind": "ca_only",
        "line_id": None,
        "name": name,
        "brand": brand,
        "wrapper": wrapper,
        "origin": _mode(r.get("country_origin") for r in ratings),
        "strength": None,
        "variants": [{
            "sku": None, "name": r.get("name"), "vitola": r.get("vitola"),
            "ring_gauge": r.get("ring_gauge"), "length": None,
            "price_single": r.get("price_usd"), "price_box": None,
            "user_rating": {"avg": None, "count": None},
            "ca_id": r.get("_id"), "ca_score": r.get("score"),
        } for r in ratings],
        "ratings": {"ca": ca_reviews, "users": {"avg": None, "count": None}},
        "taste_profile": {"notes": [], "radar": []},
        "images": [],
        "reviews": {"ca_notes": [c["tasting_note"] for c in ca_reviews if c.get("tasting_note")],
                    "forum": []},
        "social_posts": [],
        "comments": [],
    }
    doc["provenance"] = {
        "sources": ["cigar_aficionado"], "built_at": built_at, "graph_ports": GRAPH_PORTS,
        "n_variants": len(ratings), "n_ca": len(ca_reviews),
        "identity": "derived:(stripped-name,wrapper)",
        "ca_match": {"linked": False, "method": None},
        "src_hash": None,
    }
    doc["provenance"]["src_hash"] = _src_hash(doc)
    return doc
