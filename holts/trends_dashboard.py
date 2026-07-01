"""Render market_trends.json as a premium, self-contained, screen-recordable dashboard.
Minimal-luxe brand (deep ground + gold + cream, Montserrat). Data embedded inline so the HTML
opens and records with no server. Run after market_trends.py.
"""
import html
import json
import os

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "artifact")


def _col(title, tag, accent, rows, note):
    cards = []
    for i, x in enumerate(rows):
        traj = max(x["recent"], x["base"], 1)
        bw = int(100 * x["recent"] / traj)
        base_w = int(100 * x["base"] / traj)
        score = f'<span class=score>{x["market_score"]}</span>' if x.get("market_score") else ""
        why = html.escape((x.get("why") or "").strip())
        cards.append(f"""
    <div class=card style="--i:{i}">
      <div class=row1><span class=nm>{html.escape(str(x['cigar']).strip())}</span>{score}</div>
      <div class=track><i class=base style="width:{base_w}%"></i><i class=now style="width:{bw}%"></i></div>
      <div class=row2><span class=badge>{x['ratio']}&times;</span>
        <span class=delta>{x['base']} &rarr; {x['recent']} posts</span></div>
      {f'<p class=why>{why}</p>' if why else ''}
    </div>""")
    return f"""<section class=col style="--accent:{accent}">
    <h2><span class=tag>{tag}</span>{title}</h2>
    <p class=note>{note}</p>
    {''.join(cards)}
  </section>"""


def main():
    data = json.load(open(os.path.join(OUT, "market_trends.json")))
    body = (
        _col("Catching Fire", "NEW", "#c8622b", data["hot"][:8],
             "New releases the market is lighting up right now.")
        + _col("Quietly Rising", "INSIDER", "#b8863b", data["rising"][:8],
               "Established cigars accelerating — the signal no single brand sees in its own numbers.")
        + _col("Cooling Off", "FADING", "#5f7d8c", data["cooling"][:7],
               "Losing mindshare across the market."))
    doc = f"""<!doctype html><html lang=en><meta charset=utf-8>
<title>The Cigar Market Right Now</title>
<link rel=preconnect href=https://fonts.googleapis.com>
<link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@300;500;600;800&display=swap" rel=stylesheet>
<style>
*{{box-sizing:border-box;margin:0}}
body{{font-family:Montserrat,-apple-system,sans-serif;background:#14100c;color:#efe7d8;
padding:56px 48px 72px;max-width:1240px;margin:0 auto}}
.hd h1{{font-weight:800;font-size:42px;letter-spacing:-.5px;background:linear-gradient(90deg,#e8cf94,#c8622b);
-webkit-background-clip:text;background-clip:text;color:transparent}}
.hd p{{color:#9c9080;font-weight:300;margin-top:8px;font-size:15px;max-width:760px}}
.hd .src{{color:#6f6656;font-size:12.5px;margin-top:10px}}
.cols{{display:grid;grid-template-columns:repeat(3,1fr);gap:22px;margin-top:40px}}
.col h2{{font-size:19px;font-weight:600;display:flex;align-items:center;gap:9px;
padding-bottom:8px;border-bottom:1px solid #2a231a}}
.tag{{font-size:10px;font-weight:800;letter-spacing:1.5px;color:#14100c;background:var(--accent);
padding:3px 7px;border-radius:4px}}
.note{{color:#8a7f6d;font-size:12px;font-weight:300;margin:9px 0 16px;min-height:32px;line-height:1.4}}
.card{{background:#1c1710;border:1px solid #2a231a;border-radius:11px;padding:13px 15px;margin-bottom:11px;
animation:rise .5s both;animation-delay:calc(var(--i)*.06s)}}
@keyframes rise{{from{{opacity:0;transform:translateY(9px)}}to{{opacity:1;transform:none}}}}
.row1{{display:flex;justify-content:space-between;align-items:baseline;gap:8px}}
.nm{{font-weight:500;font-size:14.5px;line-height:1.25}}
.score{{font-weight:800;font-size:13px;color:var(--accent);flex-shrink:0}}
.track{{height:7px;background:#0f0c08;border-radius:4px;margin:10px 0 8px;position:relative;overflow:hidden}}
.track i{{position:absolute;left:0;top:0;height:100%;border-radius:4px;animation:grow .9s both;animation-delay:calc(var(--i)*.06s + .2s)}}
.base{{background:#3a3122}}.now{{background:var(--accent);opacity:.92}}
@keyframes grow{{from{{width:0 !important}}}}
.row2{{display:flex;align-items:center;gap:9px}}
.badge{{font-weight:800;font-size:12px;color:var(--accent)}}
.delta{{color:#7f7566;font-size:11.5px;font-weight:300}}
.why{{color:#8f8674;font-size:11.5px;font-weight:300;font-style:italic;margin-top:8px;line-height:1.45}}
.foot{{color:#5f5647;font-size:11.5px;font-weight:300;margin-top:34px;border-top:1px solid #2a231a;padding-top:14px;line-height:1.5}}
</style>
<div class=hd>
  <h1>The Cigar Market, Right Now</h1>
  <p>What the whole enthusiast market is actually talking about — and what it's quietly walking away from.
  Nobody selling cigars sees this; each shop and brand only sees its own numbers.</p>
  <p class=src>Buzz velocity from {data['n_tracked']:,} community-tracked cigars · {html.escape(data['window'])}</p>
</div>
<div class=cols>{body}</div>
<p class=foot>Method: {html.escape(data['caveat'])}</p>
</html>"""
    path = os.path.join(OUT, "cigar_market_trends.html")
    open(path, "w").write(doc)
    print(f"[dashboard] -> {path}  ({len(doc)//1024}kb, self-contained)")


if __name__ == "__main__":
    main()
