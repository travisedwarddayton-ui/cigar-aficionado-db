"""One-shot, idempotent migration: cigar_knowledge `Post` nodes → Mongo
`cigar_master.posts`. Denormalizes MENTIONS(brand) / IN_THREAD(thread) / SMOKES(cigar)
edges onto each post doc. Embeddings are NOT copied (post_detail embeds live for its
"related products" rail). Safe to re-run (upsert by post key).

Run:  .venv/bin/python migrate_posts.py
"""
from __future__ import annotations

from falkordb import FalkorDB
from pymongo import MongoClient, UpdateOne

CK = FalkorDB(host="127.0.0.1", port=6379).select_graph("cigar_knowledge")
POSTS = MongoClient("mongodb://127.0.0.1:27017").cigar_master.posts
BATCH = 2000


def ensure_indexes():
    POSTS.create_index("source")
    POSTS.create_index("ingested_at")
    POSTS.create_index("posted_at")
    POSTS.create_index("brands")
    POSTS.create_index("smoked.ca_id")


def run():
    ensure_indexes()
    after, total = "", 0
    while True:
        rows = CK.query(
            "MATCH (p:Post) WHERE p.key > $after "
            "OPTIONAL MATCH (p)-[:MENTIONS]->(b:Brand) "
            "OPTIONAL MATCH (p)-[:IN_THREAD]->(t:Thread) "
            "OPTIONAL MATCH (p)-[:SMOKES]->(sc:Cigar) "
            "WITH p, collect(DISTINCT b.name) AS brands, "
            "  head(collect(DISTINCT t.title)) AS thread, "
            "  head(collect(DISTINCT t.board)) AS board, "
            "  head(collect(DISTINCT sc.ca_id)) AS smoked_id, "
            "  head(collect(DISTINCT sc.name)) AS smoked_name "
            "RETURN p.key, p.post_id, p.source, p.author, p.posted_at, p.ingested_at, "
            "  p.text, p.url, p.vlm_done, p.image, p.video, p.poster, p.media_type, "
            "  p.likes, p.liked, p.ai_summary, p.cigar_hint, p.location, "
            "  brands, thread, board, smoked_id, smoked_name "
            "ORDER BY p.key LIMIT $lim", {"after": after, "lim": BATCH}).result_set
        if not rows:
            break
        ops = []
        for r in rows:
            key = r[0]
            doc = {
                "_id": key, "post_id": r[1], "source": r[2], "author": r[3],
                "posted_at": r[4], "ingested_at": r[5], "text": r[6], "url": r[7],
                "vlm_done": r[8], "image": r[9], "video": r[10], "poster": r[11],
                "media_type": r[12], "likes": r[13], "liked": bool(r[14]),
                "ai_summary": r[15], "cigar_hint": r[16], "location": r[17],
                "brands": [b for b in (r[18] or []) if b],
                "thread": r[19], "board": r[20],
                "smoked": ({"ca_id": r[21], "name": r[22]} if r[21] is not None else None),
            }
            ops.append(UpdateOne({"_id": key}, {"$set": doc}, upsert=True))
        POSTS.bulk_write(ops, ordered=False)
        total += len(rows)
        after = rows[-1][0]
        print(f"[posts] migrated {total} (cursor key>{after[:40]!r})", flush=True)
    print(f"[posts] DONE: {POSTS.estimated_document_count()} docs in cigar_master.posts",
          flush=True)


if __name__ == "__main__":
    run()
