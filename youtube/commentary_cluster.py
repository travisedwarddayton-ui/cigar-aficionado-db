"""LangGraph: cluster "like commentary" semantically, embedded into FalkorDB.

Each commentary UNIT (a transcript segment or a viewer comment, already attributed to a cigar)
is embedded (4096-d) and stored as a :Commentary node in the `cigar` FalkorDB graph (vector
index + ABOUT→Cigar). Units are then clustered by meaning into THEMES (HDBSCAN over the
vectors), and each theme becomes a :Theme node (Commentary-[:IN_THEME]->Theme), with the
themes a cigar's commentary hits rolled up onto the cigar doc.

  collect → embed → cluster → themes → report

This is segment-grain (distinct from the one-per-cigar raw_document embedding). Enables:
semantic "find like commentary", recurring cross-cigar themes, consensus vs outliers.

Run:  CA_EMBED_CLIENT=1 .venv/bin/python -m youtube.commentary_cluster   (embed service up)
"""
from __future__ import annotations

import hashlib
import os
import re
from collections import defaultdict
from typing import TypedDict

import numpy as np
from falkordb import FalkorDB
from langgraph.graph import StateGraph, END
from pymongo import MongoClient, UpdateOne

DB = MongoClient("mongodb://127.0.0.1:27017").cigar_master
GRAPH = FalkorDB(host="127.0.0.1", port=int(os.environ.get("CIGAR_GRAPH_PORT", "6379"))).select_graph(
    os.environ.get("CIGAR_GRAPH_NAME", "cigar"))
EMBED_DIM = 4096
MIN_CLUSTER = int(os.environ.get("CMT_MIN_CLUSTER", "6"))
EMB_BATCH = 512


def _uid(cigar_id, video_id, kind, text):
    h = hashlib.sha1(f"{cigar_id}|{video_id}|{kind}|{text}".encode()).hexdigest()[:16]
    return f"{kind}:{h}"


def _embed(texts):
    from graphsync import embedder
    out = []
    for i in range(0, len(texts), EMB_BATCH):
        out.extend(embedder.embed_texts(texts[i:i + EMB_BATCH], batch_size=64))
    return out


class S(TypedDict, total=False):
    pass


# ---------------------------------------------------------------- collect
def collect(state: S) -> S:
    units = DB.commentary_units
    units.create_index("cigar_id")
    units.create_index("theme")
    ops = []
    for d in DB.cigars.find({"commentary.transcript.0": {"$exists": True}},
                            {"name": 1, "commentary": 1}):
        cid, nm = d["_id"], d.get("name")
        for t in d["commentary"].get("transcript", []):
            txt = (t.get("text") or "").strip()
            if len(txt) < 25:
                continue
            uid = _uid(cid, t.get("video_id"), "t", txt)
            ops.append(UpdateOne({"_id": uid}, {"$set": {
                "cigar_id": cid, "cigar_name": nm, "video_id": t.get("video_id"),
                "title": t.get("title"), "kind": "transcript", "text": txt[:1200]}}, upsert=True))
        for cs in d["commentary"].get("comments", []):
            for c in cs.get("comments", []):
                txt = (c.get("text") or "").strip()
                if len(txt) < 15:
                    continue
                uid = _uid(cid, cs.get("video_id"), "c", txt)
                ops.append(UpdateOne({"_id": uid}, {"$set": {
                    "cigar_id": cid, "cigar_name": nm, "video_id": cs.get("video_id"),
                    "kind": "comment", "text": txt[:800], "author": c.get("author")}}, upsert=True))
    if ops:
        units.bulk_write(ops, ordered=False)
    print(f"[cluster] collected {units.estimated_document_count()} commentary units", flush=True)
    return {}


# ---------------------------------------------------------------- embed → FalkorDB
def embed(state: S) -> S:
    units = DB.commentary_units
    todo = list(units.find({"embedding": {"$exists": False}}))
    print(f"[cluster] embedding {len(todo)} units…", flush=True)
    try:
        GRAPH.query("CREATE VECTOR INDEX FOR (cm:Commentary) ON (cm.embedding) "
                    f"OPTIONS {{dimension:{EMBED_DIM}, similarityFunction:'cosine'}}")
    except Exception as e:
        if "already" not in str(e).lower():
            raise
    for i in range(0, len(todo), EMB_BATCH):
        chunk = todo[i:i + EMB_BATCH]
        vecs = _embed([u["text"] for u in chunk])
        units.bulk_write([UpdateOne({"_id": u["_id"]}, {"$set": {"embedding": v}})
                          for u, v in zip(chunk, vecs)], ordered=False)
        rows = [{"id": u["_id"], "cigar_id": u["cigar_id"], "kind": u["kind"],
                 "video": u.get("video_id"), "text": u["text"][:500], "vec": v}
                for u, v in zip(chunk, vecs)]
        GRAPH.query(
            "UNWIND $rows AS r MERGE (cm:Commentary {id:r.id}) "
            "SET cm.cigar_id=r.cigar_id, cm.kind=r.kind, cm.video=r.video, cm.text=r.text, "
            "cm.embedding=vecf32(r.vec) "
            "WITH cm, r MATCH (c:Cigar {id:r.cigar_id}) MERGE (cm)-[:ABOUT]->(c)", {"rows": rows})
        print(f"[cluster]   embedded {min(i+EMB_BATCH, len(todo))}/{len(todo)}", flush=True)
    return {}


def _has_index():
    try:
        for r in GRAPH.query("CALL db.indexes()").result_set:
            if "Commentary" in str(r):
                return True
    except Exception:
        pass
    return False


# ---------------------------------------------------------------- cluster
def cluster(state: S) -> S:
    from sklearn.cluster import HDBSCAN
    from sklearn.decomposition import PCA
    units = list(DB.commentary_units.find({"embedding": {"$exists": True}}, {"embedding": 1}))
    X = np.asarray([u["embedding"] for u in units], dtype="float32")
    X /= (np.linalg.norm(X, axis=1, keepdims=True) + 1e-9)
    # PCA → low-dim so density clustering works (HDBSCAN degrades badly in 4096-d)
    n_comp = min(50, X.shape[0] - 1, X.shape[1])
    Xr = PCA(n_components=n_comp, random_state=0).fit_transform(X)
    labels = HDBSCAN(min_cluster_size=MIN_CLUSTER, min_samples=1, metric="euclidean",
                     cluster_selection_method="eom").fit_predict(Xr)
    DB.commentary_units.bulk_write(
        [UpdateOne({"_id": u["_id"]}, {"$set": {"theme": int(l)}}) for u, l in zip(units, labels)],
        ordered=False)
    n_themes = len(set(int(l) for l in labels if l >= 0))
    noise = int((labels < 0).sum())
    print(f"[cluster] {len(units)} units → {n_themes} themes, {noise} noise "
          f"({100*(len(units)-noise)/len(units):.0f}% clustered, PCA-{n_comp})", flush=True)
    return {}


# ---------------------------------------------------------------- themes (label + graph)
_STOP = set("the a an and or of to in is it i you we they this that with for on at as be are was "
            "have has had not but so just like really very more most some all out up get got one "
            "cigar cigars smoke smoking im its he she his her my your me".split())


def _label(texts):
    """Cheap distinctive label: top content terms across the cluster's texts."""
    freq = defaultdict(int)
    for t in texts:
        for w in set(re.findall(r"[a-z]{4,}", (t or "").lower())):
            if w not in _STOP:
                freq[w] += 1
    top = sorted(freq, key=lambda w: -freq[w])[:5]
    return ", ".join(top)


def themes(state: S) -> S:
    GRAPH.query("MATCH (t:Theme) DETACH DELETE t")   # clear prior themes before rewriting
    units = list(DB.commentary_units.find({"theme": {"$gte": 0}},
                                          {"theme": 1, "text": 1, "cigar_id": 1}))
    by_theme = defaultdict(list)
    for u in units:
        by_theme[u["theme"]].append(u)
    # build Theme nodes + IN_THEME edges + labels
    for tid, us in by_theme.items():
        label = _label([u["text"] for u in us])
        GRAPH.query("MERGE (t:Theme {id:$id}) SET t.label=$lab, t.size=$n",
                    {"id": int(tid), "lab": label, "n": len(us)})
        GRAPH.query("MATCH (t:Theme {id:$id}) UNWIND $ids AS uid "
                    "MATCH (cm:Commentary {id:uid}) MERGE (cm)-[:IN_THEME]->(t)",
                    {"id": int(tid), "ids": [u["_id"] for u in us]})
    # roll themes a cigar hits onto its doc
    cigar_themes = defaultdict(lambda: defaultdict(int))
    for u in units:
        cigar_themes[u["cigar_id"]][u["theme"]] += 1
    labels = {int(tid): _label([u["text"] for u in us]) for tid, us in by_theme.items()}
    ops = []
    for cid, tc in cigar_themes.items():
        themes_list = [{"theme_id": int(t), "label": labels.get(int(t)), "n": n}
                       for t, n in sorted(tc.items(), key=lambda kv: -kv[1])]
        ops.append(UpdateOne({"_id": cid}, {"$set": {"commentary.themes": themes_list}}))
    if ops:
        DB.cigars.bulk_write(ops, ordered=False)
    print(f"[cluster] wrote {len(by_theme)} :Theme nodes; themes rolled onto {len(ops)} cigars",
          flush=True)
    return {}


def report(state: S) -> S:
    rows = GRAPH.query("MATCH (t:Theme) RETURN t.id, t.label, t.size ORDER BY t.size DESC LIMIT 12"
                       ).result_set
    print("[cluster] ===== TOP THEMES =====", flush=True)
    for tid, lab, n in rows:
        print(f"   theme {tid} ({n}): {lab}", flush=True)
    return {}


def build():
    g = StateGraph(S)
    for n, fn in [("collect", collect), ("embed", embed), ("cluster", cluster),
                  ("themes", themes), ("report", report)]:
        g.add_node(n, fn)
    g.set_entry_point("collect")
    g.add_edge("collect", "embed")
    g.add_edge("embed", "cluster")
    g.add_edge("cluster", "themes")
    g.add_edge("themes", "report")
    g.add_edge("report", END)
    return g.compile()


def run_once():
    return build().invoke({}, {"recursion_limit": 50})


def label_themes_llm():
    """Advanced labeling: Qwen3-30B (:8000) names + summarizes each :Theme from its members,
    grounded in the clustered snippets. Updates the :Theme nodes and the per-cigar theme labels.
    Needs the vLLM up (GPU swapped off the embed service)."""
    import json
    import re
    import requests
    url = os.environ.get("LLM_URL", "http://127.0.0.1:8000/v1/chat/completions")
    model = os.environ.get("LLM_MODEL", "qwen3-30b")
    tids = [r[0] for r in GRAPH.query("MATCH (t:Theme) RETURN t.id ORDER BY t.size DESC").result_set]
    print(f"[label] naming {len(tids)} themes via {model}", flush=True)
    new_labels = {}
    for tid in tids:
        members = [u["text"] for u in DB.commentary_units.find(
            {"theme": int(tid)}, {"text": 1}).limit(14)]
        snippets = "\n".join(f"- {m[:200]}" for m in members)
        prompt = ("These cigar-review snippets were clustered together as one theme. Give a short "
                  "theme NAME (<=5 words) and a one-sentence SUMMARY of what's discussed. "
                  'Output JSON only: {"name":"...","summary":"..."}\n\n' + snippets)
        name, summary = None, None
        for _ in range(3):
            try:
                r = requests.post(url, json={"model": model, "temperature": 0, "max_tokens": 200,
                    "messages": [{"role": "user", "content": prompt}]}, timeout=120)
                m = re.search(r"\{.*\}", r.json()["choices"][0]["message"]["content"], re.S)
                d = json.loads(m.group(0))
                name, summary = d.get("name"), d.get("summary")
                break
            except Exception:
                continue
        if not name:
            continue
        GRAPH.query("MATCH (t:Theme {id:$id}) SET t.label=$n, t.summary=$s",
                    {"id": int(tid), "n": name, "s": summary})
        new_labels[int(tid)] = {"name": name, "summary": summary}
    # refresh the labels rolled onto cigar docs
    for d in DB.cigars.find({"commentary.themes.0": {"$exists": True}}, {"commentary.themes": 1}):
        changed = False
        for th in d["commentary"]["themes"]:
            nl = new_labels.get(th.get("theme_id"))
            if nl:
                th["label"], th["summary"], changed = nl["name"], nl["summary"], True
        if changed:
            DB.cigars.update_one({"_id": d["_id"]},
                                 {"$set": {"commentary.themes": d["commentary"]["themes"]}})
    print(f"[label] named {len(new_labels)} themes", flush=True)
    for tid, nl in list(new_labels.items())[:12]:
        print(f"   theme {tid}: {nl['name']} — {nl['summary'][:80]}", flush=True)


def run_cluster_only():
    """Re-cluster from stored embeddings (no re-embed): cluster → themes → report."""
    g = StateGraph(S)
    g.add_node("cluster", cluster)
    g.add_node("themes", themes)
    g.add_node("report", report)
    g.set_entry_point("cluster")
    g.add_edge("cluster", "themes")
    g.add_edge("themes", "report")
    g.add_edge("report", END)
    return g.compile().invoke({}, {"recursion_limit": 50})


if __name__ == "__main__":
    run_once()
