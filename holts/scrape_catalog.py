"""Holt's Cigar Company catalog scraper → Mongo `holts.products`.

Holt's runs Magento 1 Enterprise; product-LINE pages are server-rendered (no JS), so a
polite plain-HTTP GET + parse is enough (no Playwright). Robots allows /cigars/* with a
3s crawl-delay; we honor it. Only catalogsearch/advancedsearch are disallowed — we never
touch those (we enumerate from the brand index, not search).

Per line page we capture the three seams the teardown needs:
  1. JSON-LD Product   -> name, brand, price range (low/high), on-site rating+reviewCount
  2. `var reviews=[..]` -> Holt's own customers' verbatim reviews (nickname/title/detail/rating/date/city)
  3. in/out-of-stock marker counts -> coarse dead-stock signal (per-size grid parse deferred)

Resumable: skips slugs already stored (unless --refresh). Fail-closed: a page that won't
parse a Product is quarantined (status recorded), never faked. Timestamps are real (this is
plain Python, not a Workflow script).

Run:  .venv/bin/python -m holts.scrape_catalog          (full catalog, resumable)
      .venv/bin/python -m holts.scrape_catalog --refresh   (re-fetch everything)
Env:  HOLTS_DELAY (sec between pages, default 3 = robots crawl-delay)
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timezone

import requests
from pymongo import MongoClient

BASE = "https://www.holts.com"
BRAND_INDEX = f"{BASE}/cigars/all-cigar-brands.html"
LINE_RE = re.compile(r'https://www\.holts\.com/cigars/all-cigar-brands/[a-z0-9][a-z0-9-]*\.html')
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/125.0 Safari/537.36")
DELAY = float(os.environ.get("HOLTS_DELAY", "3"))   # robots.txt crawl-delay: 3
RETRY_STATUS = {429, 500, 502, 503, 504}
REVIEWS_RE = re.compile(r'var\s+reviews\s*=\s*(\[.*?\])\s*;', re.S)
LDJSON_RE = re.compile(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.S)


def _now():
    return datetime.now(timezone.utc)


def _coll():
    return MongoClient().holts.products


def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    return s


def fetch(session: requests.Session, url: str, *, max_retries: int = 4) -> tuple[int, str]:
    delay = 2.0
    for _ in range(max_retries):
        try:
            r = session.get(url, timeout=30)
            if r.status_code in RETRY_STATUS:
                time.sleep(delay); delay = min(delay * 2, 30); continue
            return r.status_code, r.text
        except (requests.Timeout, requests.ConnectionError):
            time.sleep(delay); delay = min(delay * 2, 30)
    return -1, ""   # exhausted -> caller quarantines


def enumerate_lines(session: requests.Session) -> list[str]:
    """All product-line URLs, from the A-Z brand index (server-rendered, one page)."""
    code, html = fetch(session, BRAND_INDEX)
    if code != 200:
        raise SystemExit(f"[holts] brand index returned {code}; aborting (fail closed)")
    urls = sorted(set(LINE_RE.findall(html)))
    return urls


def _ld_blocks(html: str) -> list[dict]:
    out = []
    for m in LDJSON_RE.findall(html):
        try:
            d = json.loads(m)
            out.append(d)
        except Exception:
            pass
    return out


def parse_line(url: str, html: str) -> dict | None:
    """Return the parsed product doc, or None if no Product schema (quarantine upstream)."""
    slug = url.rsplit("/", 1)[-1][:-5]   # strip .html
    product = None
    breadcrumb = []
    for d in _ld_blocks(html):
        t = d.get("@type")
        if t == "Product":
            product = d
        elif t == "BreadcrumbList":
            breadcrumb = [i.get("name") for i in d.get("itemListElement", [])
                          if isinstance(i, dict) and i.get("name")]
    if not product:
        return None

    offers = product.get("offers") or {}
    if isinstance(offers, list):
        offers = offers[0] if offers else {}
    rating = product.get("aggregateRating") or {}
    brand = product.get("brand") or {}
    brand_name = brand.get("name") if isinstance(brand, dict) else brand

    # Availability: count in/out-of-stock markers across the size grid (dead-stock signal).
    low = html.lower()
    in_stock = low.count("in stock")
    out_stock = low.count("out of stock")

    # Holt's own customer reviews (verbatim), embedded as `var reviews = [...]`.
    reviews = []
    m = REVIEWS_RE.search(html)
    if m:
        try:
            reviews = json.loads(m.group(1))
        except Exception:
            reviews = []

    def _num(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return None

    return {
        "_id": slug,
        "url": url,
        "name": product.get("name"),
        "brand": brand_name,
        "breadcrumb": breadcrumb,
        "price_low": _num(offers.get("lowPrice") or offers.get("price")),
        "price_high": _num(offers.get("highPrice") or offers.get("price")),
        "currency": offers.get("priceCurrency"),
        "rating": _num(rating.get("ratingValue")),
        "review_count": int(_num(rating.get("reviewCount")) or 0),
        "in_stock_markers": in_stock,
        "out_of_stock_markers": out_stock,
        "reviews": reviews,             # verbatim customer reviews w/ per-aspect ratings
        "n_reviews_captured": len(reviews),
        "scraped_at": _now(),
        "http_status": 200,
    }


def run(refresh: bool = False):
    session = make_session()
    coll = _coll()
    coll.create_index("brand")
    urls = enumerate_lines(session)
    print(f"[holts] enumerated {len(urls)} product-line pages", flush=True)

    done = set() if refresh else set(coll.distinct("_id"))
    todo = [u for u in urls if u.rsplit('/', 1)[-1][:-5] not in done]
    print(f"[holts] {len(done)} already stored, {len(todo)} to fetch (delay {DELAY}s)", flush=True)

    ok = quarantined = 0
    for i, url in enumerate(todo, 1):
        time.sleep(DELAY)
        code, html = fetch(session, url)
        slug = url.rsplit("/", 1)[-1][:-5]
        if code != 200:
            coll.update_one({"_id": slug},
                            {"$set": {"_id": slug, "url": url, "http_status": code,
                                      "scraped_at": _now()}}, upsert=True)
            quarantined += 1
            print(f"[holts] {i}/{len(todo)} {slug} HTTP {code} (quarantined)", flush=True)
            continue
        doc = parse_line(url, html)
        if not doc:
            coll.update_one({"_id": slug},
                            {"$set": {"_id": slug, "url": url, "http_status": 200,
                                      "parse_ok": False, "scraped_at": _now()}}, upsert=True)
            quarantined += 1
            print(f"[holts] {i}/{len(todo)} {slug} no Product schema (quarantined)", flush=True)
            continue
        doc["parse_ok"] = True
        coll.replace_one({"_id": slug}, doc, upsert=True)
        ok += 1
        if i % 20 == 0 or i == len(todo):
            print(f"[holts] {i}/{len(todo)} {slug!r:40} "
                  f"${doc['price_low']}-{doc['price_high']} "
                  f"{doc['rating']}★/{doc['review_count']}rev {doc['n_reviews_captured']}captured "
                  f"(ok={ok} quar={quarantined})", flush=True)

    total = coll.count_documents({})
    good = coll.count_documents({"parse_ok": True})
    print(f"[holts] DONE — {good}/{total} lines parsed, {quarantined} quarantined this run", flush=True)


if __name__ == "__main__":
    run(refresh="--refresh" in sys.argv)
