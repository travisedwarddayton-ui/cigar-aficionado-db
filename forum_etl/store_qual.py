"""Qualitative layer in the FalkorDB cigar_knowledge graph — forum + social posts.

Unified node model so all qualitative text lives in the SAME Qwen-4096 space as the
cigars (enables cross-search: "forum chatter semantically near this cigar"):

  (:Thread {key, thread_id, title, board, section, url, source})
  (:Post {key, post_id, source, author, posted_at, text, url, embedding<4096>})
  (:Post)-[:IN_THREAD]->(:Thread)          -- forum posts
  (:Post)-[:MENTIONS]->(:Brand)            -- when a marca is named in the text

`key` is source-prefixed so ids never collide across sources. All MERGE → idempotent.
"""
from __future__ import annotations

from datetime import datetime, timezone

from graphsync.falkor_store import get_graph
from graphsync.embedder import EMBED_DIM
from graphsync.brands import extract_brand as brand_of
from forum_etl import mentions


def ensure_schema(graph) -> None:
    stmts = [
        f"CREATE VECTOR INDEX FOR (p:Post) ON (p.embedding) "
        f"OPTIONS {{dimension:{EMBED_DIM}, similarityFunction:'cosine'}}",
        "CREATE INDEX FOR (p:Post) ON (p.key)",
        "CREATE INDEX FOR (t:Thread) ON (t.key)",
    ]
    for s in stmts:
        try:
            graph.query(s)
        except Exception as e:
            if "already" not in str(e).lower():
                raise


def upsert_thread(graph, source: str, thread: dict) -> str | None:
    if thread.get("thread_id") is None:
        return None
    key = f"{source}:{thread['thread_id']}"
    props = {k: thread.get(k) for k in ("title", "board", "section", "url")
             if thread.get(k) is not None}
    props.update(source=source, thread_id=thread["thread_id"])
    graph.query("MERGE (t:Thread {key:$k}) SET t += $p", params={"k": key, "p": props})
    return key


def upsert_post(graph, source: str, post: dict, vec: list[float] | None,
                thread_key: str | None) -> None:
    key = f"{source}:{post['post_id']}"
    props = {k: post.get(k) for k in ("author", "posted_at", "text", "url",
                                      "cigar_hint", "location", "likes")
             if post.get(k) is not None}
    props.update(source=source, post_id=post["post_id"])
    images = post.get("images") or []
    props["images"] = images
    props["image"] = images[0] if images else None     # convenience: first photo
    now = datetime.now(timezone.utc).isoformat()        # drives the live feed
    if vec is not None:
        graph.query(
            "MERGE (p:Post {key:$k}) SET p += $props, p.embedding = vecf32($vec), "
            "p.ingested_at = coalesce(p.ingested_at, $now)",
            params={"k": key, "props": props, "vec": vec, "now": now})
    else:  # image-only / no-text post → node + photo, but no vector (not semantically searchable)
        graph.query(
            "MERGE (p:Post {key:$k}) SET p += $props, "
            "p.ingested_at = coalesce(p.ingested_at, $now)",
            params={"k": key, "props": props, "now": now})

    if thread_key:
        graph.query(
            "MATCH (p:Post {key:$k}),(t:Thread {key:$tk}) MERGE (p)-[:IN_THREAD]->(t)",
            params={"k": key, "tk": thread_key})

    # product link: the explicit Cigar field's brand (always), plus any brands named in text.
    brands = set(mentions.find_brands((post.get("text") or "") + " . " + (post.get("cigar_hint") or "")))
    if post.get("cigar_hint"):
        b, _matched = brand_of(post["cigar_hint"])
        if b:
            brands.add(b)
    for brand in brands:
        graph.query(
            "MATCH (p:Post {key:$k}) MERGE (b:Brand {name:$n}) "
            "SET b.curated = coalesce(b.curated,false) OR true "
            "MERGE (p)-[:MENTIONS]->(b)",
            params={"k": key, "n": brand})

    # connect the post to the ACTUAL cigar being smoked (the explicit Cigar field name-matched
    # to a CA Cigar node, best by score). Only links when we genuinely have the product.
    link_smokes(graph, key, post.get("cigar_hint"))


def link_smokes(graph, key: str, cigar_hint: str | None) -> bool:
    if not cigar_hint or not cigar_hint.strip():
        return False
    m = graph.query(
        "MATCH (c:Cigar) WHERE toUpper(c.name) CONTAINS toUpper($h) "
        "RETURN c.ca_id ORDER BY c.score DESC LIMIT 1",
        params={"h": cigar_hint.strip()}).result_set
    if not m:
        return False
    graph.query(
        "MATCH (p:Post {key:$k}),(c:Cigar {ca_id:$id}) MERGE (p)-[:SMOKES]->(c)",
        params={"k": key, "id": m[0][0]})
    return True


def counts(graph) -> dict:
    def n(q):
        return graph.query(q).result_set[0][0]
    return {
        "threads": n("MATCH (t:Thread) RETURN count(t)"),
        "posts": n("MATCH (p:Post) RETURN count(p)"),
        "mentions": n("MATCH (:Post)-[m:MENTIONS]->(:Brand) RETURN count(m)"),
    }
