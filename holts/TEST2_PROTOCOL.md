# TEST #2 — Willingness-to-pay for the cross-market sentiment layer

**Why this test exists.** Test #1 falsified the demand-arbitrage data play (multi-source demand
vs a retailer's sales: Spearman +0.09 — dead). The **only remaining data-play candidate** is the
cross-market **sentiment/aspect layer**: the whole enthusiast market's per-aspect verdict
(Flavor/Construction/Draw/Burn/Aroma/Value + consensus) on every cigar a retailer carries — the
one asset they cannot produce from their own reviews. Whether that's worth paying for is a **human
question no query can settle.** This test settles it.

## The instrument
- `holts/artifact/holts_market_verdict.html` — showable one-pager (209 carried cigars, 12 shortlisted).
- `holts/artifact/pitch_shortlist.md` — the 12 most demonstrative cards.
- Regenerate for any other retailer's shelf via `python -m holts.market_verdict` after scraping
  their catalog (that's the onboarding loop; here we test Holt's own artifact first — warmest).

## The ask (say this, then stop talking)
> "I built this from public market commentary — the whole enthusiast world's per-aspect verdict on
> cigars *you* carry, distilled from forum, YouTube and social. Your own reviews can't produce it.
> If it refreshed monthly across your full catalog, is it something you'd pay for — and what would
> you actually *do* with it?"

Then **shut up and watch what they do**, not what they say politely.

## Pre-registered criteria (set BEFORE any conversation — do not move the goalposts)
Sample: **4–6 retailers** (start with Holt's — warm; then cold). Qualitative, not statistical —
we're reading a pattern, and that limitation is stated up front.

**Signal = pull, not politeness.** "Cool / nice / interesting" is NOT a pass. Pull looks like:
unprompted questions about **price, scope (whole catalog?), update cadence, or exclusivity** —
or naming a concrete use ("I'd put this on the product page / in buyer training / the newsletter").

- **STRONG PASS** — ≥2 of the sample move toward buying (ask price/scope/cadence unprompted), or
  any one signs an LOI / pre-pays a pilot.
- **PASS** — majority point to ≥1 card as *non-obvious AND actionable* ("didn't know the market
  knocks its draw — we'd set that expectation") and want to see it for their whole catalog.
- **FAIL / KILL** — ≥half say some version of *"interesting, but I already know my catalog"* with
  no pull, or can't name what they'd do with it. If this is the pattern, the sentiment data-play is
  **also dead** → drop to services-only and rebuild the $10k/mo math around human-delivered teardowns.

## Decision rule
- STRONG PASS → there's a real recurring data product; build the sentiment subscription, price it,
  productize onboarding. Revisit the $10k/mo path as data-SaaS + services.
- PASS → viable as a paid *feature* of the teardown; sell the one-time engagement first, offer the
  refresh as the upsell (as originally planned) — but now *evidence-backed*.
- FAIL → services-only business. Honest, smaller, human-bottlenecked. Rebuild the goal math.

## Boundary
Claude builds the instrument and holds the criteria; **the human conversations are Travis's to run**
(no unsolicited retailer outreach from here). Log each retailer's response against the criteria above
before drawing the conclusion — pre-registered, per the hypothesise-don't-trial-and-error rule.
