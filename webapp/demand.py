"""Manufacturer Demand Intelligence — the per-company demand board behind cigar outreach.

Demand proxy = dated community activity on each manufacturer's cigars: volume of social
posts + engagement (likes + comments) on the Neptune community platform, joined
  neptune.social_posts.ProductId (else .LineId)  ->  product_attributes.Manufacturer.
~25% of 318k social posts carry a ProductId/LineId we can attribute to one of 163
manufacturers (~80k dated posts, 2024→now). This is an ATTENTION/demand proxy, not sales.

Cached in cigar_master.analytics_cache  _id='manufacturer_demand'  (same idiom as flavor_demand).
Rebuild:  cd /mnt/projects/dev/cigar-aficionado-db && .venv/bin/python -m webapp.demand
"""
from __future__ import annotations

import os
from collections import Counter, defaultdict
from datetime import datetime, timezone

from pymongo import MongoClient

MONGO_URI = os.environ.get("MONGO_URI", "mongodb://127.0.0.1:27017")

# how many trailing months of trend to keep, and the window (months) for rising/fading
TREND_MONTHS = 24
WINDOW = 6
MIN_POSTS = 15          # manufacturers below this are too thin to rank honestly


def _cli():
    return MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)


def _engagement(likes, comments) -> int:
    l = likes if isinstance(likes, int) else 0
    if isinstance(comments, int):
        c = comments
    elif isinstance(comments, (list, tuple)):
        c = len(comments)
    else:
        c = 0
    return l + c


def _month_add(ym: str, delta: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    idx = y * 12 + (m - 1) + delta
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def compute() -> dict:
    cli = _cli()
    nep = cli.neptune

    # ── manufacturer lookups: product_id -> mfr, and line_id -> mfr (majority vote) ──
    man_by_pid: dict[int, str] = {}
    ratings_by_man: dict[str, list] = defaultdict(list)
    nprod_by_man: Counter = Counter()
    for d in nep.product_attributes.find({}, {"product_id": 1, "Manufacturer": 1, "CARating": 1}):
        m = (d.get("Manufacturer") or "").strip()
        pid = d.get("product_id")
        if pid is None or not m:
            continue
        man_by_pid[pid] = m
        nprod_by_man[m] += 1
        r = d.get("CARating")
        if isinstance(r, (int, float)) and r > 0:
            ratings_by_man[m].append(float(r))

    line_votes: dict[int, Counter] = defaultdict(Counter)
    for d in nep.products.find({}, {"ProductId": 1, "LineId": 1}):
        pid, lid = d.get("ProductId"), d.get("LineId")
        if lid is not None and pid in man_by_pid:
            line_votes[lid][man_by_pid[pid]] += 1
    man_by_line = {l: v.most_common(1)[0][0] for l, v in line_votes.items()}

    # ── scan dated social posts, attribute to a manufacturer, accumulate demand ──
    now = datetime.now(timezone.utc)
    cur_ym = f"{now.year:04d}-{now.month:02d}"
    horizon = _month_add(cur_ym, -TREND_MONTHS)

    agg: dict[str, dict] = defaultdict(
        lambda: {"posts": 0, "eng": 0, "months": Counter(),
                 "cigars": Counter(), "cig_recent": Counter(), "cig_prior": Counter()})
    # recent vs prior windows (for rising/fading lines)
    recent_lo = _month_add(cur_ym, -WINDOW)          # inclusive-ish lower bound of recent
    prior_lo = _month_add(cur_ym, -2 * WINDOW)

    total_attributed = 0
    for d in nep.social_posts.find(
            {}, {"ProductId": 1, "LineId": 1, "CreatedOn": 1,
                 "Likes": 1, "Comments": 1, "CigarName": 1}):
        pid, lid = d.get("ProductId"), d.get("LineId")
        man = man_by_pid.get(pid) or man_by_line.get(lid)
        if not man:
            continue
        a = agg[man]
        a["posts"] += 1
        a["eng"] += _engagement(d.get("Likes"), d.get("Comments"))
        total_attributed += 1
        name = (d.get("CigarName") or "").strip()
        if name:
            a["cigars"][name] += 1
        co = d.get("CreatedOn")
        ym = co[:7] if isinstance(co, str) and len(co) >= 7 and co[4] == "-" else None
        if ym and ym >= horizon:
            a["months"][ym] += 1
            if name:
                if ym >= recent_lo:
                    a["cig_recent"][name] += 1
                elif ym >= prior_lo:
                    a["cig_prior"][name] += 1

    grand = sum(a["posts"] for a in agg.values()) or 1
    months_axis = [_month_add(cur_ym, -i) for i in range(TREND_MONTHS - 1, -1, -1)]

    board = []
    for man, a in agg.items():
        if a["posts"] < MIN_POSTS:
            continue
        recent = sum(a["months"][m] for m in months_axis[-WINDOW:])
        prior = sum(a["months"][m] for m in months_axis[-2 * WINDOW:-WINDOW])
        trend = round(100 * (recent - prior) / prior, 1) if prior else (100.0 if recent else 0.0)
        ratings = ratings_by_man.get(man, [])
        # rising / fading lines
        deltas = []
        for name in set(a["cig_recent"]) | set(a["cig_prior"]):
            deltas.append((a["cig_recent"][name] - a["cig_prior"][name], name,
                           a["cig_recent"][name], a["cig_prior"][name]))
        rising = [{"name": n, "recent": r, "prior": p}
                  for dlt, n, r, p in sorted(deltas, reverse=True)[:3] if dlt > 0]
        fading = [{"name": n, "recent": r, "prior": p}
                  for dlt, n, r, p in sorted(deltas)[:3] if dlt < 0]
        board.append({
            "manufacturer": man,
            "posts": a["posts"],
            "sov": round(100 * a["posts"] / grand, 2),
            "engagement": a["eng"],
            "eng_per_post": round(a["eng"] / a["posts"], 1),
            "trend": trend,
            "recent_posts": recent,
            "avg_ca": round(sum(ratings) / len(ratings), 1) if ratings else None,
            "n_products": nprod_by_man.get(man, 0),
            "series": [a["months"].get(m, 0) for m in months_axis],
            "top_cigars": [{"name": n, "posts": k} for n, k in a["cigars"].most_common(6)],
            "rising": rising,
            "fading": fading,
        })
    board.sort(key=lambda r: -r["posts"])

    return {
        "months": months_axis,
        "total_attributed": total_attributed,
        "n_manufacturers": len(board),
        "leaderboard": board,
        "built_at": now.isoformat(),
    }


# ── cache layer (mirrors webapp.cs flavor_demand pattern) ──────────────────────
def refresh() -> dict:
    data = compute()
    MongoClient(MONGO_URI).cigar_master.analytics_cache.replace_one(
        {"_id": "manufacturer_demand"},
        {"_id": "manufacturer_demand", "data": data}, upsert=True)
    return data


def cached() -> dict:
    doc = MongoClient(MONGO_URI).cigar_master.analytics_cache.find_one({"_id": "manufacturer_demand"})
    if doc and doc.get("data"):
        return doc["data"]
    return refresh()


if __name__ == "__main__":
    d = refresh()
    print(f"[demand] built {d['built_at']}: {d['n_manufacturers']} manufacturers, "
          f"{d['total_attributed']} attributed posts")
    for r in d["leaderboard"][:12]:
        arrow = "▲" if r["trend"] > 0 else "▼" if r["trend"] < 0 else "—"
        print(f"  {r['sov']:5.2f}%  {arrow}{abs(r['trend']):5.1f}%  {r['posts']:6d}p  "
              f"CA{r['avg_ca']}  {r['manufacturer']}")
