"""Canonical Post → cigar_master.posts projection (shared by the incremental daemon).
Denormalizes MENTIONS/IN_THREAD/SMOKES; embeddings are not copied."""
from __future__ import annotations

from pymongo import UpdateOne

_TAIL = (
    "OPTIONAL MATCH (p)-[:MENTIONS]->(b:Brand) "
    "OPTIONAL MATCH (p)-[:IN_THREAD]->(t:Thread) "
    "OPTIONAL MATCH (p)-[:SMOKES]->(sc:Cigar) "
    "WITH p, collect(DISTINCT b.name) AS brands, "
    "  head(collect(DISTINCT t.title)) AS thread, "
    "  head(collect(DISTINCT t.board)) AS board, "
    "  head(collect(DISTINCT sc.ca_id)) AS smoked_id, "
    "  head(collect(DISTINCT sc.name)) AS smoked_name "
)
_PROJ = (
    "RETURN p.key, p.post_id, p.source, p.author, p.posted_at, p.ingested_at, "
    "p.text, p.url, p.vlm_done, p.image, p.video, p.poster, p.media_type, "
    "p.likes, p.liked, p.ai_summary, p.cigar_hint, p.location, "
    "brands, thread, board, smoked_id, smoked_name"
)


def doc(r) -> dict:
    return {
        "_id": r[0], "post_id": r[1], "source": r[2], "author": r[3],
        "posted_at": r[4], "ingested_at": r[5], "text": r[6], "url": r[7],
        "vlm_done": r[8], "image": r[9], "video": r[10], "poster": r[11],
        "media_type": r[12], "likes": r[13], "liked": bool(r[14]),
        "ai_summary": r[15], "cigar_hint": r[16], "location": r[17],
        "brands": [b for b in (r[18] or []) if b], "thread": r[19], "board": r[20],
        "smoked": ({"ca_id": r[21], "name": r[22]} if r[21] is not None else None),
    }


def fetch(ck, where: str, params: dict, order_desc: bool, limit: int) -> list[dict]:
    order = "DESC" if order_desc else "ASC"
    q = (f"MATCH (p:Post) {where} {_TAIL}{_PROJ} "
         f"ORDER BY p.ingested_at {order} LIMIT $lim")
    return [doc(r) for r in ck.query(q, {**params, "lim": limit}).result_set]


def upsert(coll, docs: list[dict]) -> int:
    if not docs:
        return 0
    coll.bulk_write([UpdateOne({"_id": d["_id"]}, {"$set": d}, upsert=True) for d in docs],
                    ordered=False)
    return len(docs)
