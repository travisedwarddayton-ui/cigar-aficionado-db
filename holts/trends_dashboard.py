"""Render market_trends.json as a GRAPHICS-forward, mobile-first, self-contained dashboard.
Minimal-luxe brand (deep ground + gold + cream). Two visuals, no paragraphs:
  1. Momentum Map — SVG scatter: market score (x) vs buzz momentum (y), dot size = volume.
  2. Ranked momentum bars per category (Catching Fire / Quietly Rising / Cooling Off).
Data embedded inline; opens & records with no server. Run after market_trends.py.
"""
import html
import json
import math
import os

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "artifact")
COLOR = {"hot": "#d1682c", "rising": "#c99a3f", "cooling": "#6a8493"}


def _momentum_map(data):
    """SVG quadrant: x = market score, y = log2(momentum). Only the top movers, labels de-collided."""
    W, H, PL, PR, PT, PB = 1000, 640, 62, 34, 48, 58
    x0, x1, y0, y1 = 55, 92, -3.6, 6.2                       # data ranges
    def sx(s): return PL + (max(x0, min(x1, s)) - x0) / (x1 - x0) * (W - PL - PR)
    def sy(m): return PT + (y1 - max(y0, min(y1, m))) / (y1 - y0) * (H - PT - PB)
    # plot only the rows shown in the bars, so the map and bars agree
    rows = ([("hot", r) for r in data["hot"][:8]]
            + [("rising", r) for r in data["rising"][:8]]
            + [("cooling", r) for r in data["cooling"][:7]])
    pts = []
    for cat, r in rows:
        score = r.get("market_score") or 70
        m = math.log2(r["ratio"]) if r["ratio"] > 0 else y0
        cx, cy = sx(score), sy(m)
        rad = 6 + min(15, math.sqrt(r["recent"]) * 1.8)
        r["_xy"] = (cx, cy, rad, cat)
        pts.append(f'<circle cx="{cx:.0f}" cy="{cy:.0f}" r="{rad:.0f}" '
                   f'fill="{COLOR[cat]}" fill-opacity=".8" stroke="#14100c" stroke-width="1.5"/>')
    # greedy label placement: most important first, skip if it collides with a placed label
    cand = sorted(rows, key=lambda cr: -(cr[1]["recent"] if cr[0] != "cooling" else cr[1]["base"]))
    placed, labels = [], []
    for cat, r in cand:
        if len(labels) >= 8:
            break
        cx, cy, rad, _ = r["_xy"]
        anchor = "end" if cx > W - 210 else "start"
        lx = cx - rad - 6 if anchor == "end" else cx + rad + 6
        if any(abs(lx - px) < 150 and abs(cy - py) < 30 for px, py in placed):
            continue
        placed.append((lx, cy))
        nm = " ".join(str(r["cigar"]).split()[:3])
        labels.append(f'<text x="{lx:.0f}" y="{cy+5:.0f}" text-anchor="{anchor}" '
                      f'class="lbl">{html.escape(nm)}</text>')
    ymid = sy(0)                                              # momentum = flat line
    xmid = sx(78)                                             # "well-liked" divider
    return f"""<svg viewBox="0 0 {W} {H}" class="map" preserveAspectRatio="xMidYMid meet">
  <line x1="{PL}" y1="{ymid:.0f}" x2="{W-PR}" y2="{ymid:.0f}" class="axz"/>
  <line x1="{xmid:.0f}" y1="{PT}" x2="{xmid:.0f}" y2="{H-PB}" class="axz"/>
  <text x="{W-PR}" y="{ymid-10:.0f}" text-anchor="end" class="qd">RISING&#8202;&#8593;</text>
  <text x="{W-PR}" y="{ymid+22:.0f}" text-anchor="end" class="qd">COOLING&#8202;&#8595;</text>
  <text x="{(W)/2:.0f}" y="{H-14}" text-anchor="middle" class="axl">MARKET SCORE &#8594;</text>
  <text x="18" y="{(H)/2:.0f}" transform="rotate(-90 18 {(H)/2:.0f})" text-anchor="middle" class="axl">MOMENTUM &#8594;</text>
  {''.join(pts)}
  {''.join(labels)}
</svg>"""


def _bars(title, tag, cat, rows, data):
    mx = max([r["recent"] for r in rows] + [1])
    out = []
    for i, r in enumerate(rows):
        w = max(6, int(100 * r["recent"] / mx))
        sc = r.get("market_score")
        chip = f'<span class=sc>{sc}</span>' if sc else ""
        out.append(f"""
      <div class=bar style="--i:{i}">
        <div class=blab><span class=cig>{html.escape(str(r['cigar']).strip())}</span>{chip}</div>
        <div class=btrack><i style="width:{w}%;background:{COLOR[cat]}"></i>
          <span class=mult>{r['ratio']}&times;</span></div>
      </div>""")
    return f"""<section class=cat>
    <h2><span class=tag style="background:{COLOR[cat]}">{tag}</span>{title}</h2>
    {''.join(out)}
  </section>"""


def main():
    data = json.load(open(os.path.join(OUT, "market_trends.json")))
    doc = f"""<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>The Cigar Market, Right Now</title>
<link rel=preconnect href=https://fonts.googleapis.com>
<link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@300;500;600;800&display=swap" rel=stylesheet>
<style>
*{{box-sizing:border-box;margin:0;-webkit-text-size-adjust:100%}}
body{{font-family:Montserrat,-apple-system,sans-serif;background:#14100c;color:#efe7d8;
padding:clamp(18px,5vw,48px) clamp(14px,4vw,44px) 60px;max-width:1180px;margin:0 auto}}
h1{{font-weight:800;font-size:clamp(26px,7vw,44px);letter-spacing:-.5px;line-height:1.05;
background:linear-gradient(90deg,#e8cf94,#d1682c);-webkit-background-clip:text;background-clip:text;color:transparent}}
.sub{{color:#9c9080;font-weight:300;margin-top:8px;font-size:clamp(13px,3.4vw,15px);max-width:720px}}
.src{{color:#6f6656;font-size:12px;margin-top:9px}}
.map{{width:100%;height:auto;margin:22px 0 8px;display:block}}
.map .axz{{stroke:#3a3020;stroke-width:1.5;stroke-dasharray:4 5}}
.map .qd{{fill:#8a7f6d;font-size:15px;font-weight:700;letter-spacing:.5px}}
.map .axl{{fill:#6f6656;font-size:15px;font-weight:600;letter-spacing:1px}}
.map .lbl{{fill:#efe7d8;font-size:15px;font-weight:500}}
.legend{{display:flex;gap:16px;flex-wrap:wrap;font-size:12px;color:#9c9080;margin:2px 0 30px}}
.legend span{{display:inline-flex;align-items:center;gap:6px}}
.dot{{width:11px;height:11px;border-radius:50%;display:inline-block}}
.cats{{display:grid;grid-template-columns:1fr;gap:26px}}
@media(min-width:780px){{.cats{{grid-template-columns:repeat(3,1fr);gap:22px}}}}
h2{{font-size:clamp(16px,4.4vw,19px);font-weight:600;display:flex;align-items:center;gap:9px;
padding-bottom:10px;margin-bottom:6px;border-bottom:1px solid #2a231a}}
.tag{{font-size:10px;font-weight:800;letter-spacing:1px;color:#14100c;padding:3px 7px;border-radius:4px}}
.bar{{margin:13px 0;animation:rise .5s both;animation-delay:calc(var(--i)*.05s)}}
@keyframes rise{{from{{opacity:0;transform:translateY(7px)}}to{{opacity:1;transform:none}}}}
.blab{{display:flex;justify-content:space-between;align-items:baseline;gap:8px;margin-bottom:5px}}
.cig{{font-weight:500;font-size:clamp(13.5px,3.6vw,14.5px);line-height:1.2}}
.sc{{font-weight:800;font-size:12.5px;color:#c99a3f;flex-shrink:0}}
.btrack{{position:relative;height:22px;background:#1c1710;border-radius:5px;display:flex;align-items:center}}
.btrack i{{position:absolute;left:0;top:0;height:100%;border-radius:5px;opacity:.9;
animation:grow .9s both;animation-delay:calc(var(--i)*.05s + .15s)}}
@keyframes grow{{from{{width:0 !important}}}}
.mult{{position:relative;margin-left:auto;padding-right:9px;font-weight:800;font-size:12px;color:#efe7d8;
text-shadow:0 1px 2px #14100c}}
.foot{{color:#5f5647;font-size:11.5px;font-weight:300;margin-top:34px;border-top:1px solid #2a231a;
padding-top:14px;line-height:1.5}}
</style></head><body>
<h1>The Cigar Market, Right Now</h1>
<p class=sub>What the whole market's attention is chasing &mdash; and quietly leaving. No shop or brand
sees this; each only sees its own numbers.</p>
<p class=src>Buzz momentum across {data['n_tracked']:,} community-tracked cigars &middot; {html.escape(data['window'])}</p>
{_momentum_map(data)}
<div class=legend>
  <span><i class=dot style="background:{COLOR['hot']}"></i>Catching fire (new)</span>
  <span><i class=dot style="background:{COLOR['rising']}"></i>Quietly rising (established)</span>
  <span><i class=dot style="background:{COLOR['cooling']}"></i>Cooling off</span>
  <span>&#9679; size = volume</span>
</div>
<div class=cats>
  {_bars("Catching Fire", "NEW", "hot", data["hot"][:8], data)}
  {_bars("Quietly Rising", "INSIDER", "rising", data["rising"][:8], data)}
  {_bars("Cooling Off", "FADING", "cooling", data["cooling"][:7], data)}
</div>
<p class=foot>Method: {html.escape(data['caveat'])}</p>
</body></html>"""
    open(os.path.join(OUT, "cigar_market_trends.html"), "w").write(doc)
    open(os.path.join(OUT, "index.html"), "w").write(doc)   # served root
    print(f"[dashboard] graphics + mobile -> {OUT}/cigar_market_trends.html ({len(doc)//1024}kb)")


if __name__ == "__main__":
    main()
