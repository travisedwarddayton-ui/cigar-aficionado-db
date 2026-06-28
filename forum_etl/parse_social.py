"""Parser for the cigarscanner-social drop directory (and generic social fallbacks).

Grounded on the real files: Instagram-style cigar posts as markdown `post_<id>.md`:

    # Post 386254
    - **User:** isaac_g (Isaac Glasman)
    - **Posted:** 2026-06-12T11:25:38.313-04:00
    - **Location:** Englewood, New Jersey, United States
    - **Cigar:** Padron Damaso No. 17
    - **Likes:** 30  |  **Comments:** 0

    <caption text>
    ## Media
    - `post_386254_image1.jpg` (image)

Each post carries an explicit `Cigar:` → strong product anchor. Accompanying image files
are media (skip-and-mark, not embeddable text). Unknown TEXT formats are left for a real
parser pass (unknown=True). json/jsonl/txt/html are handled generically.
"""
from __future__ import annotations

import json
import os
import re

from bs4 import BeautifulSoup

IMG_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic", ".mp4", ".mov", ".log"}

_TEXT_KEYS = ("text", "body", "content", "review", "message", "caption", "note")
_AUTHOR_KEYS = ("author", "user", "username", "handle", "name")
_DATE_KEYS = ("posted_at", "created_at", "date", "timestamp", "time")
_ID_KEYS = ("id", "post_id", "_id", "uuid")
_CIGAR_KEYS = ("cigar", "cigar_name", "brand", "product")

_MD_FIELD = lambda raw, label: (
    m.group(1).strip() if (m := re.search(rf"\*\*{label}:\*\*\s*(.+)", raw)) else None)
_IMG_RE = re.compile(r"`(post_\d+_image\d+\.\w+)`")
_EMPTY_BODY = {"", "_(no text)_", "(no text)", "_"}


def _first(d: dict, keys):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def _parse_cigarscanner_md(raw: str, base: str) -> dict:
    pid = (m.group(1) if (m := re.search(r"#\s*Post\s+(\d+)", raw)) else
           os.path.splitext(base)[0])
    cigar = _MD_FIELD(raw, "Cigar")
    images = _IMG_RE.findall(raw)
    likes = (m.group(1) if (m := re.search(r"\*\*Likes:\*\*\s*(\d+)", raw)) else None)
    # caption = everything after the metadata bullets, before the Media section
    body = re.split(r"##\s*Media", raw)[0]
    body = re.sub(r"^#+\s.*$", "", body, flags=re.M)          # drop ALL md headings (incl "## Share On")
    body = re.sub(r"^\s*-\s*\*\*.*$", "", body, flags=re.M)   # drop "- **Field:** ..." metadata lines
    body = re.sub(r"_\(no text\)_", "", body)                 # the empty-caption placeholder
    body = body.strip()
    if body in _EMPTY_BODY:
        body = ""
    post = {
        "post_id": str(pid),
        "author": _MD_FIELD(raw, "User"),
        "posted_at": _MD_FIELD(raw, "Posted"),
        "location": _MD_FIELD(raw, "Location"),
        "cigar_hint": cigar,
        "text": body,                # may be "" — the IMAGE carries an empty-caption post
        "images": images,
        "likes": likes,
    }
    # keep the post if it has ANY content: a caption, a tagged cigar, or a photo
    posts = [post] if (body or cigar or images) else []
    return {"thread_id": None, "title": None, "board": None, "section": None,
            "url": None, "source": base, "posts": posts}


def parse_file(path: str) -> dict | None:
    base = os.path.basename(path)
    ext = os.path.splitext(path)[1].lower()
    if ext in IMG_EXT:
        return {"skip": True}            # media — mark processed, nothing to embed
    try:
        raw = open(path, encoding="utf-8", errors="replace").read()
    except Exception:
        return None
    if not raw.strip():
        return {"skip": True}

    # cigarscanner markdown
    if ext == ".md" and re.match(r"\s*#\s*Post", raw):
        return _parse_cigarscanner_md(raw, base)

    posts: list[dict] = []
    unknown = False
    if ext in (".json", ".jsonl") or raw.lstrip()[:1] in "[{":
        try:
            objs = ([json.loads(l) for l in raw.splitlines() if l.strip()]
                    if ext == ".jsonl" else
                    (json.loads(raw) if isinstance(json.loads(raw), list) else [json.loads(raw)]))
            for i, o in enumerate(objs):
                if isinstance(o, dict):
                    posts.append({"post_id": str(_first(o, _ID_KEYS) or f"{base}:{i}"),
                                  "author": _first(o, _AUTHOR_KEYS),
                                  "posted_at": _first(o, _DATE_KEYS),
                                  "text": _first(o, _TEXT_KEYS) or "",
                                  "cigar_hint": _first(o, _CIGAR_KEYS)})
        except Exception:
            unknown = True
    elif ext in (".html", ".htm"):
        posts.append({"post_id": base, "author": None, "posted_at": None, "cigar_hint": None,
                      "text": BeautifulSoup(raw, "html.parser").get_text("\n", strip=True)})
    elif ext in (".txt", ".markdown", ""):
        posts.append({"post_id": base, "author": None, "posted_at": None,
                      "cigar_hint": None, "text": raw.strip()})
    else:
        unknown = True

    posts = [p for p in posts if p.get("text", "").strip()]
    return {"thread_id": None, "title": None, "board": None, "section": None,
            "url": None, "source": base, "posts": posts, "unknown": unknown}
