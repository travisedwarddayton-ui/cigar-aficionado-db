"""Parse a saved cigargeeks (SMF) HTML page into structured thread + posts.

Grounded on the real markup: posts in `div.post_wrapper`, author in `div.poster h4`,
message in `div.inner`, msg id + timestamp in `div.keyinfo` (link `?msg=NNNN`,
date `MM/DD/YYYY HH:MM AM/PM`), board from the breadcrumb. Only topic pages carry
posts; board/home pages return None (navigation, nothing to ingest).
"""
from __future__ import annotations

import os
import re

from bs4 import BeautifulSoup

DATE_RE = re.compile(r"\b(\d{2}/\d{2}/\d{4} \d{2}:\d{2} [AP]M)\b")
TOPIC_RE = re.compile(r"topic,(\d+)\.")
MSG_RE = re.compile(r"msg=(\d+)")
MSGID_RE = re.compile(r"msg_(\d+)")


def parse_file(path: str) -> dict | None:
    with open(path, encoding="utf-8", errors="replace") as f:
        return parse_html(f.read(), path)


def parse_html(html: str, src: str = "") -> dict | None:
    s = BeautifulSoup(html, "html.parser")
    wrappers = s.select("div.post_wrapper")
    if not wrappers:
        return None  # not a topic page (board listing / home / error)

    title = s.title.get_text(strip=True) if s.title else None
    canon = s.select_one('link[rel="canonical"]')
    url = canon.get("href") if canon else None
    m = TOPIC_RE.search(url or "") or TOPIC_RE.search(src or "")
    thread_id = int(m.group(1)) if m else None

    board = section = None
    bc = s.select_one(".navigate_section, #linktree, .linktree")
    if bc:
        segs = [a.get_text(strip=True) for a in bc.select("a")
                if a.get_text(strip=True) and a.get_text(strip=True) != "►"]
        # the last crumb is the thread itself (== page title) — drop it so board resolves
        if title and segs and segs[-1] == title:
            segs = segs[:-1]
        segs = [x for x in segs if x.lower() != "cigar geeks"]  # drop site root
        if segs:
            board = segs[-1]           # the board the thread lives in
        if len(segs) >= 2:
            section = segs[-2]         # the parent section

    posts = []
    for i, w in enumerate(wrappers):
        pid = None
        a = w.select_one('div.keyinfo a[href*="msg="]')
        if a and (mm := MSG_RE.search(a.get("href", ""))):
            pid = int(mm.group(1))
        if pid is None and (mid := w.select_one('[id^="msg_"]')):
            if mm := MSGID_RE.search(mid.get("id", "")):
                pid = int(mm.group(1))

        ap = w.select_one("div.poster h4")
        author = ap.get_text(" ", strip=True) if ap else None

        posted = None
        ki = w.select_one("div.keyinfo")
        if ki and (dm := DATE_RE.search(ki.get_text(" ", strip=True))):
            posted = dm.group(1)

        inner = w.select_one("div.inner")
        text = inner.get_text("\n", strip=True) if inner else ""
        if not text:
            continue
        posts.append({
            "post_id": pid if pid is not None else (thread_id or 0) * 1000 + i,
            "idx": i, "author": author, "posted_at": posted, "text": text,
        })

    return {
        "thread_id": thread_id, "title": title, "board": board, "section": section,
        "url": url, "source": os.path.basename(src), "posts": posts,
    }


if __name__ == "__main__":
    import sys, glob
    for p in (sys.argv[1:] or glob.glob("/home/deathstar/cigargeeks-mirror/pages/topic_*.html")):
        d = parse_file(p)
        if d:
            print(f"{d['source']}: thread={d['thread_id']} board={d['board']!r} "
                  f"posts={len(d['posts'])} :: {d['title']!r}")
            p0 = d["posts"][0]
            print(f"   post0: id={p0['post_id']} by {p0['author']} @ {p0['posted_at']}")
            print(f"          {p0['text'][:120]!r}")
