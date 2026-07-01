"""Cigar Market Trend engine — the seller-invisible signal: cross-market BUZZ VELOCITY.

No single retailer or brand sees the whole market's attention accelerating or decaying in real
time. We do, from the attributed community-social corpus (fresh: 8k+ posts in 2025, 7k+ in 2026).

Honest de-confounding (the trap: "new products get buzz" is obvious to their maker):
  HOT       — newly-discussed AND high recent volume (what's catching fire)
  RISING    — ESTABLISHED (real baseline) AND accelerating (the non-obvious signal)
  COOLING   — established AND losing mindshare (a brand may not know its line is fading)

Enriched with WHY (consensus + lead aspect from the sentiment layer) where mappable.
Output: holts/artifact/market_trends.json  (feeds the dashboard).

Caveats stated in the output: single-platform sample; face-valid but NOT yet proven to lead sales.
Run:  .venv/bin/python -m holts.market_trends
"""
from __future__ import annotations

import json
import os
from collections import defaultdict

from pymongo import MongoClient

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "artifact")

# rolling periods (data runs to 2026); recent vs the prior window
RECENT = {2025, 2026}
BASE = {2023, 2024}
MIN_RECENT_HOT = 15     # a "hot" newcomer needs real recent volume
MIN_BASE_EST = 5        # "established" = had a real baseline presence
RISE = 1.8              # recent/base ratio to count as rising
COOL = 0.4              # ratio to count as cooling


def _yr(v):
    s = str(v)
    return int(s[:4]) if s[:2] in ("19", "20") else None


def main():
    os.makedirs(OUT, exist_ok=True)
    c = MongoClient()
    cm = c.cigar_master

    # sentiment by catalog cigar_id, joined to Neptune ProductId via variant sku
    sku2cid = {}
    for d in cm.cigars.find({"variants.sku": {"$exists": True}}, {"variants.sku": 1}):
        for v in d.get("variants", []):
            if v.get("sku"):
                sku2cid[v["sku"]] = d["_id"]
    sent = {d["_id"]: d["commentary"]["analytics"]
            for d in cm.cigars.find({"commentary.analytics.overall": {"$exists": True}},
                                    {"commentary.analytics": 1})}

    recent = defaultdict(int)
    base = defaultdict(int)
    name = {}
    for d in c.neptune.social_posts.find(
            {"CreatedOn": {"$ne": None}, "ProductId": {"$nin": [None, 0]}},
            {"CreatedOn": 1, "ProductId": 1, "CigarName": 1}):
        y = _yr(d["CreatedOn"])
        if y is None:
            continue
        pid = d["ProductId"]
        name[pid] = d.get("CigarName")
        if y in RECENT:
            recent[pid] += 1
        elif y in BASE:
            base[pid] += 1

    def enrich(pid):
        cid = sku2cid.get(pid)
        an = sent.get(cid) if cid else None
        if not an:
            return {}
        radar = {a["axis"]: a["value"] for a in an.get("radar", []) if "axis" in a}
        lead = max(radar, key=radar.get) if radar else None
        return {"market_score": an.get("overall"), "lead_aspect": lead,
                "why": (an.get("consensus") or "")[:200]}

    hot, rising, cooling = [], [], []
    for pid in set(list(recent) + list(base)):
        r, b = recent[pid], base[pid]
        row = {"cigar": name.get(pid), "recent": r, "base": b,
               "ratio": round((r + 1) / (b + 1), 1), **enrich(pid)}
        if b < MIN_BASE_EST and r >= MIN_RECENT_HOT:
            hot.append(row)
        elif b >= MIN_BASE_EST and (r + 1) / (b + 1) >= RISE:
            rising.append(row)
        elif b >= 8 and (r + 1) / (b + 1) <= COOL:
            cooling.append(row)

    hot.sort(key=lambda x: -x["recent"])
    rising.sort(key=lambda x: -x["ratio"])
    cooling.sort(key=lambda x: x["ratio"])

    out = {
        "generated_for": "Holt's / cigar market",
        "corpus": "attributed community-social posts (single-platform sample)",
        "window": "recent 2025-26 vs baseline 2023-24",
        "n_tracked": len(recent) + len(base),
        "caveat": "Face-valid buzz velocity; NOT yet validated as a leading indicator of sales. "
                  "Single-platform sample. Directional market attention, not a forecast.",
        "hot": hot[:15], "rising": rising[:15], "cooling": cooling[:12],
    }
    with open(os.path.join(OUT, "market_trends.json"), "w") as f:
        json.dump(out, f, indent=2)
    print(f"[trends] HOT {len(hot)} | RISING {len(rising)} | COOLING {len(cooling)}")
    for t, k in (("HOT (catching fire)", "hot"), ("RISING (established, accelerating)", "rising"),
                 ("COOLING", "cooling")):
        print(f"\n== {t} ==")
        for x in out[k][:6]:
            s = f" · {x['market_score']}/100" if x.get("market_score") else ""
            print(f"  {x['ratio']:>4}x ({x['base']:>2}→{x['recent']:>2}){s}  {str(x['cigar'])[:38]}")


if __name__ == "__main__":
    main()
