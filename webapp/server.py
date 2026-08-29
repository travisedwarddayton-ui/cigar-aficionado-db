"""Personal cigar app — FastAPI over the FalkorDB cigar_knowledge graph.

A local, single-user replica of a cigar-database app (à la cigarbase) whose
differentiator is OUR exploded ingredient taxonomy: faceted browse/filter by
brand + region + leaf-type, and Qwen-4096 "similar cigars" on every detail page.
"""
from __future__ import annotations

import os

import subprocess
import uuid
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from webapp import queries

HERE = os.path.dirname(__file__)
STATIC = os.path.join(HERE, "static")
UPLOADS = os.path.join(os.path.dirname(HERE), "uploads")
os.makedirs(UPLOADS, exist_ok=True)
IMG_EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}
VID_EXT = {"video/mp4": ".mp4", "video/webm": ".webm", "video/quicktime": ".mov"}

app = FastAPI(title="Personal Cigar Base")


@app.middleware("http")
async def _no_cache_api(request, call_next):
    """Never let the browser cache /api responses — so data changes (e.g. re-linked images)
    show up immediately without a hard refresh."""
    resp = await call_next(request)
    if request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store, must-revalidate"
    return resp


@app.post("/api/post")
async def api_create_post(text: str = Form(""), author: str = Form("me"),
                          file: UploadFile = File(...)):
    ct = (file.content_type or "").lower()
    is_video = ct in VID_EXT
    is_image = ct in IMG_EXT
    if not (is_video or is_image):
        raise HTTPException(400, f"unsupported media type: {ct}")
    ext = (VID_EXT if is_video else IMG_EXT)[ct]
    uid = uuid.uuid4().hex[:12]
    fname = f"user_{uid}{ext}"
    path = os.path.join(UPLOADS, fname)
    with open(path, "wb") as out:
        out.write(await file.read())

    poster = None
    if is_video:  # grab a poster frame so the feed has a thumbnail
        poster = f"user_{uid}.jpg"
        try:
            subprocess.run(["ffmpeg", "-y", "-i", path, "-ss", "0", "-vframes", "1",
                            os.path.join(UPLOADS, poster)], capture_output=True, timeout=30)
        except Exception:
            poster = None

    queries.create_user_post(
        key=f"user:{uid}", text=text.strip(), author=author.strip() or "me",
        media_type="video" if is_video else "image", media=fname, poster=poster,
        ingested_at=datetime.now(timezone.utc).isoformat())
    return {"ok": True, "key": f"user:{uid}", "media": fname, "media_type": "video" if is_video else "image"}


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


class LikeIn(BaseModel):
    key: str


@app.post("/api/like")
def api_like(body: LikeIn):
    """Swipe-right: like the post (+ add the matched cigar to the humidor if there is one)."""
    return {"ok": True, **queries.like_post(body.key)}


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


# ── Flavors / Discover — powered by the connected cigarscanner taxonomy graph ──
from webapp import cs as _cs

CS_IMAGES = "/mnt/projects/dev/cigarscanner-db/data/images"


@app.get("/api/cs/feed")
def api_cs_feed(offset: int = 0, limit: int = 20):
    return _cs.feed(offset=offset, limit=min(limit, 40))


@app.get("/api/search")
def api_search(q: str = "", limit: int = 24):
    return _cs.search(q, limit=min(limit, 40))


@app.get("/api/cs/facets")
def api_cs_facets():
    return _cs.facets()


@app.get("/api/cs/browse")
def api_cs_browse(q: str = "", brand: str | None = None, origin: str | None = None,
                  wrapper: str | None = None, strength: str | None = None,
                  vitola: str | None = None, sort: str = "rating",
                  page: int = 1, page_size: int = 24):
    return _cs.browse(q=q, brand=brand, origin=origin, wrapper=wrapper,
                      strength=strength, vitola=vitola, sort=sort, page=page,
                      page_size=min(page_size, 60))


@app.get("/api/cs/humidor")
def api_cs_humidor():
    return _cs.humidor_list()


class CsHumidorItem(BaseModel):
    id: int


@app.post("/api/cs/humidor")
def api_cs_humidor_add(item: CsHumidorItem):
    return _cs.humidor_add(item.id)


@app.delete("/api/cs/humidor/{pid}")
def api_cs_humidor_del(pid: int):
    return _cs.humidor_remove(pid)


@app.get("/api/cs/flavorwheel")
def api_cs_flavorwheel():
    return _cs.flavor_wheel()


@app.get("/api/cs/flavor/{note}")
def api_cs_flavor(note: str, limit: int = 30):
    return _cs.cigars_for_flavor(note, limit=min(limit, 60))


@app.get("/api/cs/flavorfamily")
def api_cs_flavorfamily(family: str, limit: int = 40):
    return _cs.cigars_for_family(family, limit=min(limit, 60))


@app.get("/api/analytics/flavor-demand")
def api_flavor_demand():
    return _cs.flavor_demand_cached()


@app.get("/api/analytics/prescriptive")
def api_prescriptive():
    return _cs.prescriptive_cached()


# ── Manufacturer Demand Intelligence — the per-company demand board for outreach ──
from webapp import demand as _demand


@app.get("/api/analytics/demand")
def api_manufacturer_demand():
    return _demand.cached()


@app.get("/demand")
def demand_page():
    return FileResponse(os.path.join(STATIC, "demand.html"))


@app.get("/analytics")
def analytics_page():
    from fastapi.responses import FileResponse
    return FileResponse(os.path.join(STATIC, "analytics.html"))


@app.get("/api/cs/cigar/{pid}")
def api_cs_cigar(pid: int):
    d = _cs.cigar_detail(pid)
    if d is None:
        raise HTTPException(404, "cigar not found")
    return d


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


# serve the cigarscanner-social photos that accompany each post
SOCIAL_MEDIA = "/home/deathstar/cigarscanner-social"
if os.path.isdir(SOCIAL_MEDIA):
    app.mount("/media", StaticFiles(directory=SOCIAL_MEDIA), name="media")
# serve user-uploaded/recorded media
app.mount("/uploads", StaticFiles(directory=UPLOADS), name="uploads")
# serve the cigarscanner image mirror (hero/band photos for the Flavors tab)
if os.path.isdir(CS_IMAGES):
    app.mount("/csimg", StaticFiles(directory=CS_IMAGES), name="csimg")

app.mount("/", StaticFiles(directory=STATIC), name="static")
