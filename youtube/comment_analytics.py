"""LangGraph: turn raw comments (cigargeeks forum + Cigars Daily YouTube) into an ANALYTIC —
a community-sentiment spider-web that mirrors the taste radar, instead of a raw comment dump.

Per cigar with enough comments, Qwen3-30B (:8000) reads them and scores community sentiment
0-100 on six review aspects (Flavor, Construction, Draw, Burn, Aroma, Value) + an overall
sentiment and a one-sentence consensus. Stored on cigar_master.cigars.commentary.analytics.

  load → analyze (batch loop, LLM) → report

Idempotent/resumable: skips cigars already analyzed (unless --force).
Run:  .venv/bin/python -m youtube.comment_analytics   (needs vLLM :8000 up)
"""
from __future__ import annotations

import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import TypedDict

import requests
from langgraph.graph import StateGraph, END
from pymongo import MongoClient, UpdateOne

DB = MongoClient("mongodb://127.0.0.1:27017").cigar_master
LLM_URL = os.environ.get("LLM_URL", "http://127.0.0.1:8000/v1/chat/completions")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen3-30b")
MIN_COMMENTS = int(os.environ.get("CA_MIN_COMMENTS", "4"))
MAX_COMMENTS = int(os.environ.get("CA_MAX_COMMENTS", "60"))
BATCH = int(os.environ.get("CA_BATCH", "8"))
AXES = ["Flavor", "Construction", "Draw", "Burn", "Aroma", "Value"]
FLAVOR_FAMS = ["Sweet/Dessert", "Nutty", "Spice", "Earth/Wood", "Coffee/Roast",
               "Floral/Citrus", "Barrel"]
FORCE = "--force" in sys.argv


NEP = MongoClient("mongodb://127.0.0.1:27017").neptune
SOCIAL_POOL = {}   # cigar_id -> [social-post texts]  (built once in load())


def build_social_pool():
    """Attribute Neptune social-post texts (the real community opinions; the Comments arrays are
    empty) to cigars: ProductId→variant sku (exact), else LineId→catalog line_id (covers posts
    whose ProductId isn't a catalog SKU)."""
    from collections import defaultdict
    sku2cig, line2cigs = {}, defaultdict(list)
    for c in DB.cigars.find({}, {"variants.sku": 1, "line_id": 1}):
        for v in c.get("variants") or []:
            if v.get("sku") is not None:
                sku2cig[v["sku"]] = c["_id"]
        if c.get("line_id") is not None:
            line2cigs[c["line_id"]].append(c["_id"])
    pool = defaultdict(list)
    for sp in NEP.social_posts.find(
            {"Text": {"$nin": [None, ""]},
             "$or": [{"ProductId": {"$ne": None}}, {"LineId": {"$ne": None}}]},
            {"ProductId": 1, "LineId": 1, "Text": 1}):
        cid = sku2cig.get(sp.get("ProductId"))
        if cid is not None:
            pool[cid].append(sp["Text"])
        else:
            for c in line2cigs.get(sp.get("LineId"), []):
                pool[c].append(sp["Text"])
    SOCIAL_POOL.clear()
    SOCIAL_POOL.update(pool)
    print(f"[analytics] social pool: {sum(len(v) for v in pool.values())} texts on "
          f"{len(pool)} cigars (ProductId + LineId)", flush=True)


def _comments(d):
    """ALL comment sources for a cigar, deduped: cigargeeks forum + YouTube comments + the
    cigar's social posts + Neptune social-post texts."""
    raw = []
    for f in d.get("reviews", {}).get("forum", []):
        if f.get("text"):
            raw.append(("forum", f["text"]))
    for cs in d.get("commentary", {}).get("comments", []):
        for c in cs.get("comments", []):
            if c.get("text"):
                raw.append(("youtube", c["text"]))
    for sp in d.get("social_posts", []) or []:
        if sp.get("text"):
            raw.append(("social", sp["text"]))
    for t in SOCIAL_POOL.get(d["_id"], []):
        raw.append(("social", t))
    seen, out = set(), []
    for src, t in raw:
        k = (t or "").strip().lower()[:120]
        if k and k not in seen:
            seen.add(k)
            out.append((src, t))
    return out


def _analyze(d):
    name = d.get("name")
    all_coms = _comments(d)
    if len(all_coms) < MIN_COMMENTS:
        return None   # grounding guard: never fabricate an analytic from too few/zero comments
    coms = all_coms[:MAX_COMMENTS]   # LLM reads a sample; displayed count is the TRUE total
    numbered = "\n".join(f"- {t[:240]}" for _, t in coms)
    prompt = (
        f"Community comments & reviews about the cigar \"{name}\" (cigar forum + YouTube):\n"
        f"{numbered}\n\n"
        f"1) Rate how the COMMUNITY feels on each aspect 0-100 (50 = mixed/neutral, higher = "
        f"more positive; if not discussed use 50). Aspects: {', '.join(AXES)}. Plus overall "
        f"sentiment 0-100 and a one-sentence consensus.\n"
        f"2) Rate the FLAVOR PROFILE the reviewers actually describe, 0-100 intensity per family "
        f"(0 = not mentioned): {', '.join(FLAVOR_FAMS)}.\n"
        f"Output JSON only:\n"
        f'{{"Flavor":n,"Construction":n,"Draw":n,"Burn":n,"Aroma":n,"Value":n,'
        f'"overall":n,"consensus":"...","flavor":{{"Sweet/Dessert":n,"Nutty":n,"Spice":n,'
        f'"Earth/Wood":n,"Coffee/Roast":n,"Floral/Citrus":n,"Barrel":n}}}}')
    body = {"model": LLM_MODEL, "temperature": 0, "max_tokens": 250,
            "messages": [{"role": "user", "content": prompt}]}
    for _ in range(3):
        try:
            r = requests.post(LLM_URL, json=body, timeout=120)
            m = re.search(r"\{.*\}", r.json()["choices"][0]["message"]["content"], re.S)
            j = json.loads(m.group(0))
            radar = [{"axis": a, "value": max(0, min(100, int(j.get(a, 50))))} for a in AXES]
            fj = j.get("flavor") or {}
            flavor = [{"family": f, "value": max(0, min(100, int(fj.get(f, 0) or 0)))}
                      for f in FLAVOR_FAMS]
            return {"_id": d["_id"], "analytics": {
                "radar": radar, "flavor": flavor,
                "overall": max(0, min(100, int(j.get("overall", 50)))),
                "consensus": (j.get("consensus") or "")[:300],
                "n_comments": len(all_coms), "n_sampled": len(coms),
                "built_at": datetime.now(timezone.utc).isoformat()}}
        except Exception:
            continue
    return None


class S(TypedDict, total=False):
    _todo: list
    done: int
    rounds: int


def load(state: S) -> S:
    print(f"[analytics] MIN_COMMENTS={MIN_COMMENTS} force={FORCE}", flush=True)
    build_social_pool()
    if FORCE:
        n = DB.cigars.update_many({"commentary.analytics": {"$exists": True}},
                                  {"$unset": {"commentary.analytics": ""}}).modified_count
        print(f"[analytics] force: cleared {n} existing analytics", flush=True)
    return {"done": 0, "rounds": 0}


def _eligible(limit):
    """Candidate cigars = ANY comment source (forum / YouTube / social posts / Neptune social
    pool), not yet analyzed, with >= MIN_COMMENTS total."""
    done = {c["_id"] for c in DB.cigars.find({"commentary.analytics": {"$exists": True}}, {"_id": 1})}
    cand = set(SOCIAL_POOL.keys())
    for c in DB.cigars.find({"$or": [{"reviews.forum.0": {"$exists": True}},
                                     {"commentary.comments.0": {"$exists": True}},
                                     {"social_posts.0": {"$exists": True}}]}, {"_id": 1}):
        cand.add(c["_id"])
    out = []
    for cid in cand - done:
        d = DB.cigars.find_one({"_id": cid},
                               {"name": 1, "reviews.forum": 1, "commentary": 1, "social_posts": 1})
        if d and len(_comments(d)) >= MIN_COMMENTS:
            out.append(d)
            if len(out) >= limit:
                break
    return out


def analyze(state: S) -> S:
    todo = _eligible(BATCH)
    if not todo:
        return {"_todo": []}
    with ThreadPoolExecutor(max_workers=BATCH) as ex:
        res = [r for r in ex.map(_analyze, todo) if r]
    if res:
        DB.cigars.bulk_write(
            [UpdateOne({"_id": r["_id"]}, {"$set": {"commentary.analytics": r["analytics"]}})
             for r in res], ordered=False)
    n = state["done"] + len(res)
    print(f"[analytics] round {state['rounds']+1}: +{len(res)} analyzed (total {n})", flush=True)
    return {"_todo": todo, "done": n, "rounds": state["rounds"] + 1}


def report(state: S) -> S:
    n = DB.cigars.count_documents({"commentary.analytics": {"$exists": True}})
    print(f"[analytics] ===== {n} cigars have a community-sentiment radar =====", flush=True)
    for d in DB.cigars.find({"commentary.analytics.n_comments": {"$gte": 20}}).sort(
            "commentary.analytics.n_comments", -1).limit(5):
        a = d["commentary"]["analytics"]
        rad = ", ".join(f"{x['axis']} {x['value']}" for x in a["radar"])
        print(f"   {d['name']} (n={a['n_comments']}, overall {a['overall']}): {rad}", flush=True)
        print(f"      \"{a['consensus']}\"", flush=True)
    return {}


def _route(state: S) -> str:
    return "more" if state.get("_todo") else "report"


def build():
    g = StateGraph(S)
    g.add_node("load", load)
    g.add_node("analyze", analyze)
    g.add_node("report", report)
    g.set_entry_point("load")
    g.add_edge("load", "analyze")
    g.add_conditional_edges("analyze", _route, {"more": "analyze", "report": "report"})
    g.add_edge("report", END)
    return g.compile()


if __name__ == "__main__":
    build().invoke({}, {"recursion_limit": 5000})
