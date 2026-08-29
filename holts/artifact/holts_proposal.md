# Holt's — Outreach Proposal (grounded)

**One asset you don't own: the whole market's verdict on the cigars you sell.**

*All numbers below are computed from real ingested data — Holt's own catalog + reviews joined to
a cross-market sentiment layer distilled from cigar forums, YouTube and social. Nothing invented.
Regenerate: `.venv/bin/python -m holts.market_verdict`.*

---

## Cold email (send-ready)

**Subject:** The market's verdict on 209 cigars you carry — one you can't see from your own reviews

Hi [name],

I built something from your own shelf and I'd rather show it than describe it.

For **209 of the cigars Holt's carries**, I distilled what the *entire* enthusiast market says about
each one — a per-aspect read (Flavor, Construction, Draw, Burn, Aroma, Value) plus a one-line
consensus, pulled from thousands of forum, YouTube and social comments. It's the one view your own
product pages can't produce, because it isn't your customers — it's everyone's.

Here's why it's not a vanity metric. On **37 of those 209**, Holt's has **5 or fewer of its own
reviews** — so the page can't really tell a shopper what the cigar is. The market can:

- **Liga Privada Aniversario** — *0 Holt's reviews.* Market (45 comments): Flavor **92**, Aroma **85**,
  but Value **55** (people love it, flag the price). You're selling it with no voice on the page; the
  market wrote the copy for you.
- **Joya de Nicaragua Antaño Dark Corojo** — Holt's shows **3.0★ (3 reviews)**, which reads like a
  weak cigar. The market (13 comments) says Flavor **85**, Draw **40** — it's not a bad cigar, it's a
  *draw* cigar. That's a merchandising fix, not a delisting.
- **CAO Arcana** — Holt's **5.0★ from 1 review.** Market (45 comments): lead on Flavor, set
  expectations on Draw. One glowing review isn't positioning; 45 is.

None of this is "you're stocking the wrong things" — you already carry what the market wants. It's
**how each cigar should be described, positioned and expectation-set**, at the aspect level, for the
cigars where your own reviews are too thin to do it.

I've put the live one-pager here: [link to holts_market_verdict.html]. If it's useful, there's a
one-time teardown that does this across your whole catalog and turns it into product-page copy,
buyer-training notes and a "gems vs. draw-risk" merchandising list.

Worth 15 minutes?

— Travis
[phone] · [email]

---

## What's behind it (for the call, not the email)

| Layer | Source | Real count |
|---|---|---|
| Holt's catalog | scraped `holts.products` | **546** products parsed |
| Holt's own reviews | on-page JSON-LD + `var reviews` | **12,930** customer reviews |
| Cross-market verdict | forum + YouTube + social, distilled per aspect | **2,044** cigars with a 6-aspect radar |
| Joined to Holt's shelf | token-overlap entity resolution (86%) | **209** carried cigars with a market verdict |
| Well-grounded (≥12 market comments) | grounding guard | **160** of the 209 |
| Thin own-signal (≤5 Holt's reviews, market-rich) | the gap | **37** of the 209 |

**Honesty rails (do not cross):**
- This is **not** demand-arbitrage. We tested "market buzz predicts your sales" — Spearman +0.09,
  dead. We don't claim to know your numbers.
- This is **not** "the market disagrees with your rating" — audience-confounded, we don't sell that.
- The additive, defensible thing is the **aspect-level market distillation on cigars your own
  reviews can't describe** — positioning, not prediction.

---

## The offer ladder (cash-first)

1. **Free teaser (this artifact)** — the market's verdict on your shelf. Already built. Door-opener.
2. **One-time teardown — fixed fee $2,500–5,000.** Full catalog: per-cigar positioning + product-page
   copy + buyer-training sheet + a "lead-with vs. set-expectations" merchandising list. First cash,
   first reference logo.
3. **Living refresh — $500–1,000/mo (upsell, after the teardown proves out).** The verdict re-runs as
   new commentary lands; flags cigars whose market read is shifting. Only pitched once #2 lands.

---

## Which players can we do this for *today*?

- **Holt's — YES, fully.** We have their catalog, their own reviews, and the 209-cigar join. This
  proposal is real and send-ready now. *(Warm anchor — Test #2's warmest target.)*
- **Neptune Cigar — PARTIAL.** We hold their full ~19.9k catalog + social, but **not their own
  review/sales signal**, so we can show the market-verdict layer but not the "your thin reviews vs.
  the market" gap that makes the Holt's pitch bite. Needs a review scrape to reach parity.
- **Everyone else (Famous Smoke, CI/STG, JR, Small Batch, Atlantic…) — NOT YET.** Same generator,
  but each needs its catalog + reviews scraped first. That scrape→generate step **is** the onboarding
  loop, and it's ~a day per retailer, not a rebuild.

**So:** one send-ready, fully-grounded proposal today (Holt's). To reach 100, the machine already
exists — the work is scraping N more catalogs and re-running `market_verdict.py`, not new tech.
