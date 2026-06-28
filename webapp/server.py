"""Personal cigar app — FastAPI over the FalkorDB cigar_knowledge graph.

A local, single-user replica of a cigar-database app (à la cigarbase) whose
differentiator is OUR exploded ingredient taxonomy: faceted browse/filter by
brand + region + leaf-type, and Qwen-4096 "similar cigars" on every detail page.
"""
from __future__ import annotations

import os

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from webapp import queries

HERE = os.path.dirname(__file__)
STATIC = os.path.join(HERE, "static")

app = FastAPI(title="Personal Cigar Base")


@app.get("/api/facets")
def api_facets():
    return queries.facets()


@app.get("/api/cigars")
def api_cigars(q: str = "", brand: str | None = None, origin: str | None = None,
               wrapper_region: str | None = None, wrapper_type: str | None = None,
               filler_region: str | None = None, min_score: int = 0,
               max_price: float | None = None, sort: str = "score_desc",
               page: int = 1, page_size: int = 24):
    return queries.browse(q=q, brand=brand, origin=origin, wrapper_region=wrapper_region,
                          wrapper_type=wrapper_type, filler_region=filler_region,
                          min_score=min_score, max_price=max_price, sort=sort,
                          page=page, page_size=min(page_size, 100))


@app.get("/api/feed")
def api_feed(before: str | None = None, brand: str | None = None, limit: int = 25):
    return queries.feed(before=before, brand=brand, limit=min(limit, 60))


@app.get("/api/feed/since")
def api_feed_since(after: str, limit: int = 50):
    return {"count": queries.feed_count_since(after),
            "items": queries.feed_since(after, limit=min(limit, 60))}


@app.get("/api/post/{key:path}")
def api_post(key: str):
    d = queries.post_detail(key)
    if d is None:
        raise HTTPException(404, "post not found")
    return d


class CommentIn(BaseModel):
    key: str
    text: str
    author: str | None = None


@app.get("/api/comments")
def api_comments(key: str):
    from forum_etl import comments
    return {"comments": comments.get_comments(key)}


@app.post("/api/comment")
def api_comment(c: CommentIn):
    from forum_etl import comments
    try:
        saved = comments.add_comment(c.key, c.text, c.author)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "comment": saved,
            "note": "saved to MongoDB; will be folded into this post's embedding on the next ETL cycle"}


@app.get("/api/cigar/{ca_id}")
def api_cigar(ca_id: int):
    d = queries.detail(ca_id)
    if d is None:
        raise HTTPException(404, "cigar not found")
    return d


class HumidorItem(BaseModel):
    ca_id: int
    qty: int | None = 1
    note: str | None = None
    price: float | None = None
    vendor: str | None = None
    location: str | None = None
    purchase_date: str | None = None


@app.get("/api/humidor")
def api_humidor():
    return queries.humidor_list()


@app.post("/api/humidor")
def api_humidor_add(item: HumidorItem):
    queries.humidor_upsert(**item.model_dump())
    return {"ok": True}


@app.delete("/api/humidor/{ca_id}")
def api_humidor_del(ca_id: int):
    queries.humidor_remove(ca_id)
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


# serve the cigarscanner-social photos that accompany each post
SOCIAL_MEDIA = "/home/deathstar/cigarscanner-social"
if os.path.isdir(SOCIAL_MEDIA):
    app.mount("/media", StaticFiles(directory=SOCIAL_MEDIA), name="media")

app.mount("/", StaticFiles(directory=STATIC), name="static")
