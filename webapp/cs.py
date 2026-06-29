"""Read queries over the cigarscanner FalkorDB graph (the connected taxonomy
graph built in /mnt/projects/dev/cigarscanner-db).

Powers the "Flavors" discover tab: flavor wheel -> cigars (hero images) ->
detail with a flavor radar, controlled-taxonomy chips and a live Qwen-4096
"similar cigars" rail. Read-only; separate graph from cigar_knowledge.
"""
from __future__ import annotations

import os

from falkordb import FalkorDB

CS_HOST = os.environ.get("CS_FALKOR_HOST", "127.0.0.1")
CS_PORT = int(os.environ.get("CS_FALKOR_PORT", "6385"))
CS_GRAPH = os.environ.get("CS_FALKOR_GRAPH", "cigarscanner")
IMG_BASE = "/csimg/"  # mounted to cigarscanner-db/data/images

# family -> accent colour (shared by wheel + radar)
FAMILY_COLOR = {
    "Sweet/Dessert": "#d98a8a", "Nutty": "#c79a5c", "Spice": "#cf6f4a",
    "Earth/Wood": "#9a8053", "Coffee/Roast": "#7a5638",
    "Floral/Citrus": "#c9b15a", "Barrel": "#9a6b4f",
}


def _g():
    return FalkorDB(host=CS_HOST, port=CS_PORT).select_graph(CS_GRAPH)


def _img(path):
    return (IMG_BASE + path) if path else None


def flavor_wheel() -> dict:
    g = _g()
    res = g.query(
        "MATCH (fn:FlavorNote)-[:IN_FAMILY]->(f:FlavorFamily) "
        "OPTIONAL MATCH (:Product)-[:TASTES_OF]->(fn) "
        "RETURN f.name AS fam, fn.name AS note, count(*) AS n "
        "ORDER BY fam, n DESC").result_set
    fams: dict[str, dict] = {}
    for fam, note, n in res:
        fams.setdefault(fam, {"family": fam, "color": FAMILY_COLOR.get(fam, "#c9a35a"),
                              "notes": []})
        fams[fam]["notes"].append({"name": note, "n": n})
    return {"families": list(fams.values())}


def cigars_for_flavor(note: str, limit: int = 30) -> dict:
    g = _g()
    res = g.query(
        "MATCH (p:Product)-[r:TASTES_OF]->(:FlavorNote {name:$n}) "
        "OPTIONAL MATCH (p)-[:MADE_BY]->(b:Brand) "
        "OPTIONAL MATCH (p)-[:HAS_STRENGTH]->(s:Strength) "
        "OPTIONAL MATCH (p)-[:HAS_IMAGE]->(i:Image {downloaded:true}) "
        "WITH p, b, s, r, collect(i.local_path) AS imgs "
        "RETURN p.ProductId AS id, p.Name AS name, b.Name AS brand, "
        "s.Name AS strength, imgs[0] AS img, r.weight AS weight "
        "ORDER BY weight DESC, p.RatingCount DESC LIMIT $lim",
        {"n": note, "lim": limit}).result_set
    items = [{"id": r[0], "name": r[1], "brand": r[2], "strength": r[3],
              "img": _img(r[4]), "weight": r[5]} for r in res]
    return {"note": note, "count": len(items), "items": items}


def feed(offset: int = 0, limit: int = 20) -> dict:
    """Fused social feed: each post is a community photo (cigarscanner-social)
    JOINED to the master Product it's about, surfaced with RICH taxonomy facts
    (brand, origin, strength, wrapper, vitola, ratings, flavor) — not a caption.
    """
    g = _g()
    res = g.query(
        # ONE card per product: pick the most-recent post, count the rest.
        "MATCH (sp:SocialPost)-[:ABOUT]->(p:Product) "
        "WITH p, sp ORDER BY sp.posted_at DESC "
        "WITH p, collect(sp.key) AS ks, collect(sp.author) AS au, "
        "  collect(sp.text) AS tx, collect(sp.image) AS im, "
        "  collect(sp.source) AS sr, collect(sp.posted_at) AS dt, count(sp) AS np "
        "WITH p, au[0] AS author, tx[0] AS text, im[0] AS image, sr[0] AS source, "
        "  dt[0] AS posted, np AS nposts "
        "ORDER BY posted DESC SKIP $off LIMIT $lim "
        "OPTIONAL MATCH (p)-[:MADE_BY]->(b:Brand) "
        "OPTIONAL MATCH (p)-[:FROM_ORIGIN]->(c:Country) "
        "OPTIONAL MATCH (p)-[:HAS_STRENGTH]->(s:Strength) "
        "OPTIONAL MATCH (p)-[:HAS_WRAPPER]->(w:Wrapper) "
        "OPTIONAL MATCH (p)-[:HAS_SHAPE]->(v:Vitola) "
        "OPTIONAL MATCH (p)-[:TASTES_OF]->(fn:FlavorNote) "
        "OPTIONAL MATCH (p)-[:HAS_IMAGE]->(pi:Image {downloaded:true}) "
        "WITH p, author, text, image, source, posted, nposts, b, c, s, w, v, "
        "  collect(DISTINCT fn.name)[0..4] AS flavors, "
        "  collect(DISTINCT pi.local_path) AS pimgs "
        "RETURN p.ProductId AS _k, author, text, image, source, posted, "
        "  p.ProductId, p.Name, b.Name, c.Name, s.Name, w.Name, v.Name, "
        "  p.RingGauge, p.SinglePriceMin, p.AvgRating, p.RatingCount, "
        "  p.ca_score, flavors, pimgs, nposts "
        "ORDER BY posted DESC",
        {"off": offset, "lim": limit}).result_set

    def best_prod_img(paths):
        # prefer the official line-band shot, else any downloaded product image
        paths = [p for p in (paths or []) if p]
        if not paths:
            return None
        band = next((p for p in paths if "cigarlineimgopt" in p), None)
        return _img(band or paths[0])

    items = [{"key": r[0], "author": r[1], "text": r[2], "image": r[3],
              "source": r[4], "posted_at": r[5],
              "id": r[6], "name": r[7], "brand": r[8], "origin": r[9],
              "strength": r[10], "wrapper": r[11], "vitola": r[12],
              "ring_gauge": r[13], "price": r[14], "rating": r[15],
              "rating_count": r[16], "ca_score": r[17], "flavors": r[18] or [],
              "product_img": best_prod_img(r[19]), "nposts": r[20]}
             for r in res]
    return {"items": items, "offset": offset, "count": len(items)}


_FACETS = [("brand", "MADE_BY", "Brand"), ("origin", "FROM_ORIGIN", "Country"),
           ("wrapper", "HAS_WRAPPER", "Wrapper"), ("strength", "HAS_STRENGTH", "Strength"),
           ("vitola", "HAS_SHAPE", "Vitola")]


def facets(top: int = 30) -> dict:
    g = _g()
    out = {}
    for key, rel, lbl in _FACETS:
        rows = g.query(
            f"MATCH (p:Product)-[:{rel}]->(x:{lbl}) "
            f"RETURN x.Name AS name, count(p) AS n ORDER BY n DESC LIMIT {top}"
        ).result_set
        out[key] = [{"name": r[0], "n": r[1]} for r in rows if r[0]]
    return out


def browse(q="", brand=None, origin=None, wrapper=None, strength=None,
           vitola=None, sort="rating", page=1, page_size=24) -> dict:
    g = _g()
    params = {}
    parts = ["(p:Product)"]
    for key, val, rel, lbl in [("brand", brand, "MADE_BY", "Brand"),
                               ("origin", origin, "FROM_ORIGIN", "Country"),
                               ("wrapper", wrapper, "HAS_WRAPPER", "Wrapper"),
                               ("strength", strength, "HAS_STRENGTH", "Strength"),
                               ("vitola", vitola, "HAS_SHAPE", "Vitola")]:
        if val:
            parts.append(f"(p)-[:{rel}]->(:{lbl} {{Name:${key}}})")
            params[key] = val
    match = "MATCH " + ", ".join(parts)
    if q:
        match += " WHERE toLower(p.Name) CONTAINS toLower($q)"
        params["q"] = q
    total = g.query(match + " RETURN count(p)", params).result_set[0][0]
    order = {"rating": "p.AvgRating DESC", "price_asc": "p.SinglePriceMin ASC",
             "price_desc": "p.SinglePriceMin DESC", "name": "p.Name ASC",
             "ca": "p.ca_score DESC"}.get(sort, "p.AvgRating DESC")
    params["sk"] = (page - 1) * page_size
    params["lm"] = page_size
    rows = g.query(
        match + " WITH p ORDER BY " + order + " SKIP $sk LIMIT $lm "
        "OPTIONAL MATCH (p)-[:MADE_BY]->(b:Brand) "
        "OPTIONAL MATCH (p)-[:HAS_STRENGTH]->(s:Strength) "
        "OPTIONAL MATCH (p)-[:HAS_IMAGE]->(i:Image {downloaded:true}) "
        "WITH p, b, s, collect(i.local_path) AS imgs "
        "RETURN p.ProductId, p.Name, b.Name, s.Name, imgs, p.AvgRating, "
        "p.SinglePriceMin, p.ca_score", params).result_set

    def band(paths):
        paths = [x for x in (paths or []) if x]
        return _img(next((x for x in paths if "cigarlineimgopt" in x), paths[0])) if paths else None

    items = [{"id": r[0], "name": r[1], "brand": r[2], "strength": r[3],
              "img": band(r[4]), "rating": r[5], "price": r[6], "ca_score": r[7]}
             for r in rows]
    return {"items": items, "total": total, "page": page}


def humidor_list() -> dict:
    g = _g()
    rows = g.query(
        "MATCH (:Humidor {user:'me'})-[h:HOLDS]->(p:Product) "
        "OPTIONAL MATCH (p)-[:MADE_BY]->(b:Brand) "
        "OPTIONAL MATCH (p)-[:HAS_STRENGTH]->(s:Strength) "
        "OPTIONAL MATCH (p)-[:HAS_IMAGE]->(i:Image {downloaded:true}) "
        "WITH p, b, s, h, collect(i.local_path) AS imgs "
        "RETURN p.ProductId, p.Name, b.Name, s.Name, imgs, h.added "
        "ORDER BY h.added DESC").result_set

    def band(paths):
        paths = [x for x in (paths or []) if x]
        return _img(next((x for x in paths if "cigarlineimgopt" in x), paths[0])) if paths else None

    items = [{"id": r[0], "name": r[1], "brand": r[2], "strength": r[3],
              "img": band(r[4])} for r in rows]
    return {"items": items, "count": len(items)}


def humidor_add(pid: int) -> dict:
    g = _g()
    g.query(
        "MATCH (p:Product {ProductId:$id}) MERGE (h:Humidor {user:'me'}) "
        "MERGE (h)-[r:HOLDS]->(p) ON CREATE SET r.added=timestamp(), r.qty=1",
        {"id": pid})
    return {"ok": True}


def humidor_remove(pid: int) -> dict:
    g = _g()
    g.query("MATCH (:Humidor {user:'me'})-[r:HOLDS]->(:Product {ProductId:$id}) "
            "DELETE r", {"id": pid})
    return {"ok": True}


def in_humidor(pid: int) -> bool:
    g = _g()
    r = g.query("MATCH (:Humidor {user:'me'})-[:HOLDS]->(:Product {ProductId:$id}) "
                "RETURN count(*)", {"id": pid}).result_set
    return bool(r and r[0][0])


def cigar_detail(pid: int) -> dict | None:
    g = _g()
    base = g.query(
        "MATCH (p:Product {ProductId:$id}) "
        "OPTIONAL MATCH (p)-[:IN_LINE]->(l:Line) "
        "OPTIONAL MATCH (p)-[:MADE_BY]->(b:Brand) "
        "OPTIONAL MATCH (p)-[:FROM_ORIGIN]->(c:Country) "
        "OPTIONAL MATCH (p)-[:HAS_WRAPPER]->(w:Wrapper) "
        "OPTIONAL MATCH (p)-[:HAS_SHADE]->(sh:WrapperColor) "
        "OPTIONAL MATCH (p)-[:HAS_STRENGTH]->(s:Strength) "
        "OPTIONAL MATCH (p)-[:HAS_SHAPE]->(v:Vitola) "
        "RETURN p.Name, p.Description, b.Name, l.Name, c.Name, w.Name, sh.Name, "
        "sh.rank, s.Name, s.rank, v.Name, p.RingGauge, p.SinglePriceMin, "
        "p.AvgRating, p.RatingCount, p.CARating",
        {"id": pid}).result_set
    if not base:
        return None
    r = base[0]
    d = {"id": pid, "name": r[0], "description": r[1], "brand": r[2], "line": r[3],
         "origin": r[4], "wrapper": r[5], "shade": r[6], "shade_rank": r[7],
         "strength": r[8], "strength_rank": r[9], "vitola": r[10],
         "ring_gauge": r[11], "price": r[12], "rating": r[13],
         "rating_count": r[14], "ca_rating": r[15]}
    # flavor profile (weighted) grouped by family -> for the radar
    fl = g.query(
        "MATCH (p:Product {ProductId:$id})-[t:TASTES_OF]->(fn:FlavorNote)"
        "-[:IN_FAMILY]->(f:FlavorFamily) "
        "RETURN fn.name AS note, f.name AS fam, t.weight AS w ORDER BY w DESC",
        {"id": pid}).result_set
    d["flavors"] = [{"note": x[0], "family": x[1], "weight": x[2]} for x in fl]
    # radar: max weight per family
    radar: dict[str, float] = {}
    for x in fl:
        radar[x[1]] = max(radar.get(x[1], 0), x[2] or 0)
    d["radar"] = [{"family": f, "value": v, "color": FAMILY_COLOR.get(f, "#c9a35a")}
                  for f, v in radar.items()]
    # images
    imgs = g.query(
        "MATCH (p:Product {ProductId:$id})-[:HAS_IMAGE]->(i:Image {downloaded:true}) "
        "RETURN i.local_path, i.kind, i.caption "
        "ORDER BY CASE i.kind WHEN 'line_band' THEN 0 WHEN 'single' THEN 1 ELSE 2 END",
        {"id": pid}).result_set
    d["images"] = [{"url": _img(x[0]), "kind": x[1], "caption": x[2]} for x in imgs]
    # live Qwen-4096 nearest neighbours (uses stored embeddings; no GPU needed)
    sim = g.query(
        "MATCH (p:Product {ProductId:$id}) WHERE p.embedding IS NOT NULL "
        "CALL db.idx.vector.queryNodes('Product','embedding',9,p.embedding) "
        "YIELD node, score WHERE node.ProductId <> $id "
        "OPTIONAL MATCH (node)-[:HAS_IMAGE]->(i:Image {downloaded:true}) "
        "OPTIONAL MATCH (node)-[:MADE_BY]->(b:Brand) "
        "WITH node, score, b, collect(i.local_path) AS imgs "
        "RETURN node.ProductId, node.Name, b.Name, imgs[0], score "
        "ORDER BY score LIMIT 8", {"id": pid}).result_set
    d["similar"] = [{"id": x[0], "name": x[1], "brand": x[2], "img": _img(x[3]),
                     "dist": x[4]} for x in sim]

    # vision structured data (Qwen2.5-VL) aggregated over this product's images
    vis = g.query(
        "MATCH (p:Product {ProductId:$id})-[:HAS_IMAGE]->(i:Image) "
        "OPTIONAL MATCH (i)-[:HAS_MOTIF]->(m:BandMotif) "
        "OPTIONAL MATCH (i)-[:HAS_BAND_COLOR]->(bc:BandColor) "
        "OPTIONAL MATCH (i)-[:IS_TYPE]->(it:ImageType) "
        "RETURN collect(DISTINCT m.name), collect(DISTINCT bc.name), "
        "collect(DISTINCT it.name)", {"id": pid}).result_set
    pv = g.query(
        "MATCH (p:Product {ProductId:$id})-[:HAS_IMAGE]->(:Image)"
        "-[:READS_BAND]->(b:Brand)<-[:MADE_BY]-(p) RETURN count(*)",
        {"id": pid}).result_set
    if vis and any(vis[0]):
        d["vision"] = {"motifs": vis[0][0], "colors": vis[0][1],
                       "types": vis[0][2],
                       "photo_verified": bool(pv and pv[0][0])}
    # forum culture (cigargeeks) discussing this cigar's brand
    forum = g.query(
        "MATCH (p:Product {ProductId:$id})-[:MADE_BY]->(b:Brand)"
        "<-[:MENTIONS_BRAND]-(cp:CulturePost) "
        "RETURN cp.author, cp.text, cp.thread LIMIT 4", {"id": pid}).result_set
    d["forum"] = [{"author": x[0], "text": (x[1] or "")[:400], "thread": x[2]}
                  for x in forum]
    d["in_humidor"] = bool(g.query(
        "MATCH (:Humidor {user:'me'})-[:HOLDS]->(:Product {ProductId:$id}) "
        "RETURN count(*)", {"id": pid}).result_set[0][0])
    return d
