"""User comments on posts — stored in MongoDB, folded into the post's next embedding.

One document per post (keyed by the FalkorDB Post.key), holding a `comments` array of
{text, author, ts}. `embedded_comment_count` records how many comments were included in
the post's last embedding; when len(comments) > that, the post is 'dirty' and the ETL's
re-embed step recomputes its vector to include the new comments.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

from pymongo import MongoClient

MONGO_URI = os.environ.get("MONGO_URI", "mongodb://127.0.0.1:27017")

_coll = None


def coll():
    global _coll
    if _coll is None:
        _coll = MongoClient(MONGO_URI, serverSelectionTimeoutMS=4000)["cigar_aficionado"]["post_comments"]
    return _coll


def add_comment(post_key: str, text: str, author: str | None = None) -> dict:
    text = (text or "").strip()
    if not text:
        raise ValueError("empty comment")
    c = {"text": text, "author": (author or "me"),
         "ts": datetime.now(timezone.utc).isoformat()}
    coll().update_one(
        {"_id": post_key},
        {"$push": {"comments": c}, "$setOnInsert": {"embedded_comment_count": 0}},
        upsert=True)
    return c


def get_comments(post_key: str) -> list[dict]:
    d = coll().find_one({"_id": post_key})
    return (d or {}).get("comments", [])


def dirty_posts(limit: int = 50) -> list[dict]:
    """Posts whose comment count exceeds what was last embedded (need re-embedding)."""
    cur = coll().find({"$expr": {"$gt": [
        {"$size": {"$ifNull": ["$comments", []]}},
        {"$ifNull": ["$embedded_comment_count", 0]},
    ]}}).limit(limit)
    return list(cur)


def mark_embedded(post_key: str, n: int) -> None:
    coll().update_one({"_id": post_key}, {"$set": {"embedded_comment_count": n}})
