"""Detect cigar-brand mentions in free text → canonical Brand names.

Reuses the curated marca dictionary (graphsync.brands). Longest-first, word-boundary,
case-insensitive. High precision on multi-word marcas; single common-word marcas
(e.g. "Punch") can occasionally false-positive — acceptable for a qualitative link,
and every mention keeps its source post for provenance.
"""
from __future__ import annotations

import re

from graphsync.brands import CANON_BRANDS, BRAND_ALIASES

# surface form (as written) -> canonical brand
_SURF_TO_CANON: dict[str, str] = {b: b for b in CANON_BRANDS}
for alias, canon in BRAND_ALIASES.items():
    _SURF_TO_CANON.setdefault(alias.title(), canon)

# single-token marcas that are also ordinary English words → require care (kept, but listed)
_AMBIGUOUS = {"Punch", "Onyx", "Credo", "Avo", "Fonseca"}

_surfaces = sorted(_SURF_TO_CANON, key=len, reverse=True)
_PATTERN = re.compile(
    r"(?<![A-Za-z])(" + "|".join(re.escape(s) for s in _surfaces) + r")(?![A-Za-z])",
    re.IGNORECASE,
)
_UPPER_TO_CANON = {s.upper(): c for s, c in _SURF_TO_CANON.items()}


def find_brands(text: str | None) -> list[str]:
    """Return de-duplicated canonical brand names mentioned in the text (order-stable)."""
    if not text:
        return []
    out: list[str] = []
    for m in _PATTERN.finditer(text):
        canon = _UPPER_TO_CANON.get(m.group(1).upper())
        if canon and canon not in out:
            out.append(canon)
    return out
