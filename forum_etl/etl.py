"""Qualitative ETL — watches drop directories, embeds new posts on the GPU (via the
shared embed service), and loads them into the FalkorDB cigar_knowledge graph.

  discover_new_files → embed_upsert (drain, per-file) → END

Sources (directory-listen): each run scans the source dirs and processes files that are
new or changed since last run (watermark = path→mtime in scratch/forum_processed.json).
Idempotent (graph MERGE + watermark), resumable, safe to run on a cron while files arrive.

Embedding is delegated to the shared GPU service (CA_EMBED_CLIENT=1) — one 8B model total.
"""
from __future__ import annotations

import json
import os
import glob as _glob
from typing import TypedDict

from langgraph.graph import StateGraph, END

from graphsync.embedder import embed_texts
from forum_etl import parse_smf, parse_social, store_qual, comments as C

SOURCES = [
    {"name": "cigargeeks", "dir": "/home/deathstar/cigargeeks-mirror/pages",
     "glob": "*.html", "kind": "smf"},
    {"name": "cigarscanner-social", "dir": "/home/deathstar/cigarscanner-social",
     "glob": "*", "kind": "social"},
    # cubancigarwebsite = structured Cuban marca/vitola reference (DESIGN §9B Q9). Empty at
    # build time -> format-detecting handler for now; TODO structured parser on first real file.
    {"name": "cubancigarwebsite", "dir": "/home/deathstar/cubancigarwebsite-mirror",
     "glob": "*", "kind": "social"},
]
STATE_FILE = "/mnt/projects/dev/cigar-aficionado-db/scratch/forum_processed.json"
MAX_FILES_PER_RUN = int(os.environ.get("FORUM_BATCH", "150"))
PARSERS = {"smf": parse_smf.parse_file, "social": parse_social.parse_file}


def _load_state() -> dict:
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE) as f:
            return json.load(f)
    return {}


def _save_state(st: dict) -> None:
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.replace(tmp, STATE_FILE)


class ETLState(TypedDict, total=False):
    pending: list[dict]
    files_done: int
    posts_done: int


def discover(state: ETLState) -> ETLState:
    st = _load_state()
    pending = []
    for src in SOURCES:
        if not os.path.isdir(src["dir"]):
            continue
        for path in sorted(_glob.glob(os.path.join(src["dir"], src["glob"]))):
            if not os.path.isfile(path):
                continue
            mtime = os.path.getmtime(path)
            if st.get(path, 0) < mtime:
                pending.append({"source": src["name"], "kind": src["kind"],
                                "path": path, "mtime": mtime})
            if len(pending) >= MAX_FILES_PER_RUN:
                break
    return {"pending": pending}


def embed_upsert(state: ETLState) -> ETLState:
    pending = state.get("pending", [])
    if not pending:
        return {"files_done": 0, "posts_done": 0}
    graph = store_qual.get_graph()
    store_qual.ensure_schema(graph)
    st = _load_state()
    files_done = posts_done = 0

    for item in pending:
        doc = PARSERS[item["kind"]](item["path"])
        if doc is None or doc.get("skip"):
            st[item["path"]] = item["mtime"]      # nav page / media / empty — mark done, skip
            files_done += 1
            continue
        if doc.get("unknown"):
            print(f"[etl] UNKNOWN format, skipped (not marked): {item['path']}")
            continue                              # leave unmarked so a real parser retries it
        posts = doc.get("posts", [])
        if posts:
            # product-anchored embedding text = tagged cigar + caption (so even an
            # empty-caption photo post embeds near the right products via its cigar).
            for p in posts:
                et = " . ".join(x for x in (p.get("cigar_hint"), p.get("text")) if x).strip()
                p["_embed_text"] = et or None
            to_embed = [(i, p["_embed_text"]) for i, p in enumerate(posts) if p["_embed_text"]]
            vecs = embed_texts([t for _, t in to_embed]) if to_embed else []
            vmap = {to_embed[j][0]: vecs[j] for j in range(len(vecs))}
            tkey = store_qual.upsert_thread(graph, item["source"], doc)
            for i, post in enumerate(posts):
                post.setdefault("url", doc.get("url"))
                store_qual.upsert_post(graph, item["source"], post, vmap.get(i), tkey)
            posts_done += len(posts)
        st[item["path"]] = item["mtime"]
        files_done += 1

    _save_state(st)
    c = store_qual.counts(graph)
    print(f"[etl] +{files_done} files, +{posts_done} posts  "
          f"(graph: {c['posts']} posts, {c['threads']} threads, {c['mentions']} mentions)")
    return {"files_done": files_done, "posts_done": posts_done}


def reembed_commented(state: ETLState) -> ETLState:
    """Re-embed posts that gained comments since their last embedding (comments folded in)."""
    dirty = C.dirty_posts()
    if not dirty:
        return {}
    graph = store_qual.get_graph()
    done = 0
    for d in dirty:
        key = d["_id"]
        row = graph.query("MATCH (p:Post {key:$k}) RETURN p.text, p.cigar_hint",
                          params={"k": key}).result_set
        if not row:
            continue
        text, hint = row[0]
        cms = d.get("comments", [])
        parts = [hint, text] + [c.get("text") for c in cms]
        embed_text = " . ".join(x for x in parts if x).strip()
        if not embed_text:
            continue
        vec = embed_texts([embed_text])[0]
        graph.query("MATCH (p:Post {key:$k}) SET p.embedding = vecf32($v), p.comment_count = $n",
                    params={"k": key, "v": vec, "n": len(cms)})
        C.mark_embedded(key, len(cms))
        done += 1
    if done:
        print(f"[etl] re-embedded {done} post(s) with new comments")
    return {}


def build_graph():
    g = StateGraph(ETLState)
    g.add_node("discover", discover)
    g.add_node("embed_upsert", embed_upsert)
    g.add_node("reembed_comments", reembed_commented)
    g.set_entry_point("discover")
    g.add_edge("discover", "embed_upsert")
    g.add_edge("embed_upsert", "reembed_comments")
    g.add_edge("reembed_comments", END)
    return g.compile()


def run_once() -> dict:
    return build_graph().invoke({})


if __name__ == "__main__":
    r = run_once()
    print(f"[etl] run complete: {r.get('files_done',0)} files, {r.get('posts_done',0)} posts")
