"""TEST #2 instrument — "Market Verdict Cards" for Holt's shelf.

The one asset a retailer does NOT own: for every cigar Holt's carries, the WHOLE enthusiast
market's verdict distilled per aspect (Flavor/Construction/Draw/Burn/Aroma/Value + consensus),
grounded in thousands of forum+YouTube+social comments. Holt's has a star rating and a few
reviews; they do not have this. The test is whether that's "shut up and take my money" or
"I already know this" — a HUMAN test; this only builds the thing you put in front of them.

Value framing (honest): the additive part is the ASPECT-LEVEL market distillation (how to
describe/position each cigar — lead with its strength, set expectations on its weak axis), NOT
"the market disagrees with your rating" (that's confounded by audience). Holt's own rating is
shown only for context.

Outputs (holts/artifact/):
  market_verdict_cards.json  — all carried cigars w/ a grounded market analytic
  pitch_shortlist.md         — the ~12 most demonstrative cards for the conversation
  holts_market_verdict.html  — a showable one-pager

Run:  .venv/bin/python -m holts.market_verdict
"""
from __future__ import annotations

import html
import json
import os

from pymongo import MongoClient

from youtube.commentary_graph import build_index, _compute_map

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "artifact")
MIN_GROUNDING = 12   # only pitch cards backed by >=12 comments (above the >=4 build-time guard)


def _cards():
    c = MongoClient()
    cm = c.cigar_master
    sent = {d["_id"]: d["commentary"]["analytics"]
            for d in cm.cigars.find({"commentary.analytics.radar": {"$exists": True}},
                                    {"commentary.analytics": 1})}
    tok2ids, meta = build_index()
    by_cid = {}   # dedupe: one card per catalog cigar, keep the Holt's line w/ most reviews
    for h in c.holts.products.find({"parse_ok": True},
                                   {"name": 1, "price_low": 1, "price_high": 1,
                                    "rating": 1, "review_count": 1}):
        cid, _ = _compute_map(h.get("name") or "", tok2ids, meta)
        an = sent.get(cid)
        if not an:
            continue
        radar = {a["axis"]: a["value"] for a in an.get("radar", []) if "axis" in a}
        if not radar:
            continue
        prev = by_cid.get(cid)
        if prev and prev["holts_reviews"] >= h.get("review_count", 0):
            continue
        lead = max(radar, key=radar.get)
        weak = min(radar, key=radar.get)
        by_cid[cid] = {
            "cigar": h["name"],
            "holts_price": [h.get("price_low"), h.get("price_high")],
            "holts_rating": h.get("rating"),
            "holts_reviews": h.get("review_count", 0),
            "market_overall": an.get("overall"),
            "market_n_comments": an.get("n_comments", 0),
            "radar": radar,
            "lead_strength": lead,
            "lead_value": radar[lead],
            "watch_out": weak,
            "watch_value": radar[weak],
            "spread": radar[lead] - radar[weak],
            "consensus": (an.get("consensus") or "").strip(),
            "positioning": f"Lead with {lead}; set expectations on {weak}.",
        }
    return list(by_cid.values())


def _shortlist(cards, k=12):
    """Most demonstrative: well-grounded AND with a clear positioning spread."""
    pool = [c for c in cards if c["market_n_comments"] >= MIN_GROUNDING and c["consensus"]]
    pool.sort(key=lambda c: (c["market_n_comments"] * 0.4 + c["spread"] * 2), reverse=True)
    out, per_brand = [], {}
    for c in pool:                        # cap 2 per brand (first token) for pitch variety
        b = (c["cigar"].split() or [""])[0].lower()
        if per_brand.get(b, 0) >= 2:
            continue
        per_brand[b] = per_brand.get(b, 0) + 1
        out.append(c)
        if len(out) >= k:
            break
    return out


def _html(cards, short):
    axes = ["Flavor", "Construction", "Draw", "Burn", "Aroma", "Value"]
    rows = []
    for c in short:
        bars = "".join(
            f'<td><div class=bar><i style="width:{c["radar"].get(a,0)}%"></i></div>'
            f'<span>{c["radar"].get(a,0)}</span></td>' for a in axes)
        pr = c["holts_price"]
        price = f"${pr[0]:.2f}–{pr[1]:.2f}" if pr[0] else "—"
        rows.append(
            f'<div class=card><div class=hd><b>{html.escape(c["cigar"])}</b>'
            f'<span class=meta>{price} · Holt&rsquo;s {c["holts_rating"] or "—"}&#9733; '
            f'({c["holts_reviews"]} reviews)</span></div>'
            f'<div class=pos>{html.escape(c["positioning"])} '
            f'<span class=g>grounded in {c["market_n_comments"]} market comments</span></div>'
            f'<table class=radar><tr><th>'
            + "</th><th>".join(axes) + f"</th></tr><tr>{bars}</tr></table>"
            f'<p class=con>&ldquo;{html.escape(c["consensus"][:280])}&rdquo;</p></div>')
    return f"""<!doctype html><meta charset=utf-8><title>Holt's · Market Verdict</title>
<style>
body{{font:15px/1.5 -apple-system,Segoe UI,Roboto,sans-serif;max-width:820px;margin:40px auto;
padding:0 20px;color:#1a1a1a;background:#faf8f5}}
h1{{font-size:26px;margin:0 0 4px}}.sub{{color:#8a7f72;margin:0 0 28px}}
.card{{background:#fff;border:1px solid #ece5db;border-radius:12px;padding:18px 20px;margin:0 0 16px;
box-shadow:0 1px 3px rgba(0,0,0,.04)}}
.hd{{display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap}}
.hd b{{font-size:17px}}.meta{{color:#8a7f72;font-size:13px}}
.pos{{margin:6px 0 12px;font-weight:600;color:#7a5c1e}}.g{{font-weight:400;color:#a99;font-size:12px}}
table.radar{{width:100%;border-collapse:collapse;margin-bottom:10px}}
.radar th{{font-size:11px;color:#8a7f72;font-weight:500;text-align:center;padding-bottom:3px}}
.radar td{{text-align:center;padding:0 3px}}
.bar{{height:6px;background:#efe9e0;border-radius:3px;overflow:hidden}}
.bar i{{display:block;height:100%;background:#b8863b}}
.radar td span{{font-size:11px;color:#666}}
.con{{margin:0;color:#4a4a4a;font-style:italic;font-size:13.5px}}
</style>
<h1>The Market&rsquo;s Verdict on Your Shelf</h1>
<p class=sub>What the whole enthusiast world says about {len(cards)} cigars Holt&rsquo;s carries —
distilled per aspect from forum, YouTube &amp; social commentary. Your own reviews can&rsquo;t
produce this. ({len(short)} shown.)</p>
{''.join(rows)}
"""


def main():
    os.makedirs(OUT, exist_ok=True)
    cards = _cards()
    short = _shortlist(cards)
    with open(os.path.join(OUT, "market_verdict_cards.json"), "w") as f:
        json.dump(cards, f, indent=2)
    with open(os.path.join(OUT, "pitch_shortlist.md"), "w") as f:
        f.write(f"# Holt's — Market Verdict pitch shortlist\n\n"
                f"{len(cards)} carried cigars have a grounded whole-market verdict; "
                f"{len(short)} most demonstrative below.\n\n")
        for c in short:
            f.write(f"## {c['cigar']}  ·  {c['market_n_comments']} comments\n"
                    f"- **{c['positioning']}**  (Holt's own: {c['holts_rating']}★, "
                    f"{c['holts_reviews']} reviews)\n"
                    f"- Market: {'  '.join(f'{a} {v}' for a,v in c['radar'].items())}\n"
                    f"- Consensus: {c['consensus'][:240]}\n\n")
    with open(os.path.join(OUT, "holts_market_verdict.html"), "w") as f:
        f.write(_html(cards, short))
    print(f"[verdict] {len(cards)} cards, {len(short)} shortlisted -> {OUT}/")
    print(f"  showable one-pager: {OUT}/holts_market_verdict.html")


if __name__ == "__main__":
    main()
