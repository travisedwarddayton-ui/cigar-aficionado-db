"""Demand-vs-shelf analysis for Holt's — the load-bearing test of whether the teardown has
a real, data-driven reason to exist (or is a shiny object).

Entity resolution reuses the codebase's PRIMARY resolver (token-overlap, threshold 0.6) from
youtube.commentary_graph — no GPU. Maps Holt's catalog lines -> catalog cigar_ids, then joins
against the attributed market-demand signal (Cigars Daily commentary units per cigar).

Proxies (stated honestly, not hidden):
  demand  = # attributed commentary units for a cigar   (enthusiast attention; one-channel sample)
  shelf   = Holt's on-site review_count                 (sales/popularity proxy; biased by listing age)

Q2 EMPHASIS  : Spearman(demand, shelf) over co-present cigars — low = shelf ignores demand.
Q1 COVERAGE  : of the top-N most-discussed cigars, how many does Holt's carry vs miss.
               *** Only valid on a COMPLETE catalog scrape *** (alphabetical scrape makes late-letter
               brands look "missed" mid-run — the artifact caught on the half-scrape).

Run:  .venv/bin/python -m holts.demand_gap
"""
from __future__ import annotations

from collections import Counter

import numpy as np
from pymongo import MongoClient

from youtube.commentary_graph import build_index, _compute_map

TOP_N = 60


def _rank(a):
    o = a.argsort(); r = np.empty_like(o, float); r[o] = np.arange(len(a)); return r


def main():
    c = MongoClient()
    scraped = c.holts.products.count_documents({"parse_ok": True})
    attempted = c.holts.products.count_documents({})   # every enumerated URL, incl. legit quarantines
    # Complete = the scraper attempted the whole enumeration (572); quarantines (samplers/
    # accessories/404s w/ no Product schema) are legitimately unparseable, not "missing".
    complete = attempted >= 570
    print(f"Holt's catalog: {scraped} parsed / {attempted} attempted "
          f"({'COMPLETE' if complete else 'PARTIAL — Q1 coverage NOT trustworthy yet'})")

    tok2ids, meta = build_index()
    print(f"catalog index: {len(meta)} cigars")

    holts = list(c.holts.products.find({"parse_ok": True},
                 {"name": 1, "review_count": 1, "rating": 1}))
    rows = []
    for h in holts:
        cid, score = _compute_map(h.get("name") or "", tok2ids, meta)
        if cid is not None:
            rows.append({"name": h["name"], "cid": cid, "rev": h.get("review_count", 0)})
    print(f"\n=== ENTITY RESOLUTION ===")
    print(f"matched {len(rows)}/{len(holts)} lines ({100*len(rows)/max(len(holts),1):.0f}%)")

    demand = Counter()
    for u in c.cigar_master.commentary_units.find({}, {"cigar_id": 1}):
        demand[u.get("cigar_id")] += 1
    carried = {r["cid"] for r in rows}
    for r in rows:
        r["demand"] = demand.get(r["cid"], 0)
    co = [r for r in rows if r["demand"] > 0]

    # Q2 emphasis
    print(f"\n=== Q2 EMPHASIS (co-present n={len(co)}) ===")
    if len(co) >= 10:
        d = np.array([r["demand"] for r in co], float)
        s = np.array([r["rev"] for r in co], float)
        sp = np.corrcoef(_rank(d), _rank(s))[0, 1]
        print(f"Spearman(market demand, Holt's sales) = {sp:+.2f}  "
              f"-> {(1-sp)*100:.0f}% of demand structure not reflected in shelf emphasis")

    # Q1 coverage — only meaningful on a complete scrape
    print(f"\n=== Q1 COVERAGE (top {TOP_N} most-discussed cigars) ===")
    if not complete:
        print("SKIPPED — catalog scrape incomplete; coverage would be a scrape artifact "
              "(late-alphabet brands falsely 'missed'). Re-run when scrape hits 560+.")
        return
    top = [cid for cid, _ in demand.most_common(TOP_N)]
    missed = [cid for cid in top if cid not in carried]
    print(f"Holt's carries {TOP_N - len(missed)}/{TOP_N}, MISSES {len(missed)}")
    print("top genuinely-missed (market wants, not on Holt's shelf):")
    for cid in missed[:15]:
        print(f"   {demand[cid]:>4} mentions  {meta.get(cid, {}).get('name', '?')[:44]}")


if __name__ == "__main__":
    main()
