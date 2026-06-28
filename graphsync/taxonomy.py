"""Canonical cigar-ingredient taxonomy + normalizer.

Cigar Aficionado mashes two orthogonal axes into each blend string:
  - geographic REGION (where the leaf grew)        -> Region nodes
  - leaf CHARACTER (variety + shade/curing style)  -> LeafType nodes
...and pollutes both with abbreviations, typos, casing, encoding corruption, and
multi-region blends (comma- / slash- / space-joined).

`parse_component()` resolves one raw field string into ({regions}, {leaftypes}, [unmapped])
using a greedy longest-first span-claiming match over the alias tables below. Blends
explode into multiple regions; nothing is silently dropped — anything unrecognised is
returned in `unmapped` so the caller can log it.

The alias tables are GROUNDED in the actual distinct values in cigar_aficionado.ratings
(complete scan 2026-06-28). New surface forms surface as `unmapped`, never as bad data.
"""
from __future__ import annotations

import re

# ── canonical regions: name -> parent region (None = top-level country) ──────────
CANON_REGION: dict[str, str | None] = {
    "Dominican Republic": None, "Cuba": None, "Nicaragua": None, "Honduras": None,
    "Mexico": None, "Ecuador": None, "Brazil": None, "Jamaica": None,
    "Costa Rica": None, "Panama": None, "Peru": None, "Colombia": None,
    "Canary Islands": None, "Bahamas": None, "Philippines": None, "Cameroon": None,
    "U.S.A.": None, "Indonesia": None, "Italy": None,
    "Central America": None, "Caribbean": None,
    # sub-regions (PART_OF a country)
    "Connecticut": "U.S.A.", "Pennsylvania": "U.S.A.",
    "Sumatra": "Indonesia", "Java": "Indonesia",
    "San Andrés": "Mexico",
}

# surface form (lowercased) -> canonical region
REGION_ALIASES: dict[str, str] = {
    # Dominican Republic
    "dominican republic": "Dominican Republic", "dom. rep.": "Dominican Republic",
    "dom. rep": "Dominican Republic", "dom.rep.": "Dominican Republic",
    "dom rep.": "Dominican Republic", "dom .rep.": "Dominican Republic",
    # Honduras
    "honduras": "Honduras", "hond.": "Honduras", "hon.": "Honduras", "hondura": "Honduras",
    # Nicaragua
    "nicaragua": "Nicaragua", "nica.": "Nicaragua", "nic.": "Nicaragua",
    "nicaraga": "Nicaragua", "nicragua": "Nicaragua", "nicarauga": "Nicaragua",
    # Cuba
    "cuba": "Cuba", "cubaœœ": "Cuba",
    # Mexico / San Andrés
    "mexico": "Mexico", "mex.": "Mexico",
    "san andrés": "San Andrés", "san andres": "San Andrés",
    # Ecuador
    "ecuador": "Ecuador", "ecu.": "Ecuador", "ecaudor": "Ecuador",
    # Jamaica
    "jamaica": "Jamaica", "jam.": "Jamaica",
    # Canary Islands
    "canary islands": "Canary Islands", "canary island": "Canary Islands",
    "canary isl.": "Canary Islands", "can. isl.": "Canary Islands",
    # U.S.A. + sub-regions
    "u.s.a.": "U.S.A.", "u.s.a": "U.S.A.", "usa": "U.S.A.",
    "connecticut": "Connecticut", "conneticut": "Connecticut",
    "conn.": "Connecticut", "conn": "Connecticut",
    "pennsylvania": "Pennsylvania",
    # Indonesia + sub-regions
    "indonesia": "Indonesia", "sumatra": "Sumatra", "java": "Java",
    # the rest
    "brazil": "Brazil", "costa rica": "Costa Rica", "panama": "Panama",
    "peru": "Peru", "colombia": "Colombia", "columbia": "Colombia",
    "philippines": "Philippines", "phillippines": "Philippines",
    "phillipines": "Philippines", "philipines": "Philippines",
    "cameroon": "Cameroon", "bahamas": "Bahamas", "italy": "Italy",
    "central america": "Central America", "caribbean": "Caribbean",
}

# ── canonical leaf types: name -> facet (varietal | style) ───────────────────────
CANON_LEAFTYPE: dict[str, str] = {
    "Shade-grown": "style", "Sun-grown": "style", "Broadleaf": "style",
    "Maduro": "style", "Colorado": "style", "Natural": "style",
    "Oscuro": "style", "Claro": "style", "Candela": "style",
    "Habano": "varietal", "Corojo": "varietal", "Criollo": "varietal",
}
LEAFTYPE_ALIASES: dict[str, str] = {
    "shade-grown": "Shade-grown", "shade grown": "Shade-grown", "shade": "Shade-grown",
    "sun-grown": "Sun-grown", "sun grown": "Sun-grown",
    "broadleaf": "Broadleaf", "braodleaf": "Broadleaf",
    "habano": "Habano", "corojo": "Corojo", "criollo": "Criollo", "maduro": "Maduro",
}

# tokens that are known noise/placeholders — recognised so they don't pollute `unmapped`
_NOISE = {"tktk", "tk", "special", "blend", "special blend", "mediano", "m"}

# separator chars to ignore when checking for leftover content
_SEP = re.compile(r"[\s,/.\-]+")


def _claim(text_l: str, aliases: dict[str, str]) -> list[tuple[int, str]]:
    """Greedy longest-first: return [(pos, canonical)] for non-overlapping matches."""
    spans: list[tuple[int, int]] = []
    out: list[tuple[int, str]] = []
    for surf in sorted(aliases, key=len, reverse=True):
        start = 0
        while (i := text_l.find(surf, start)) >= 0:
            j = i + len(surf)
            if not any(s < j and i < e for s, e in spans):
                spans.append((i, j))
                out.append((i, aliases[surf]))
            start = j
    return out, spans


def parse_component(raw: str | None) -> tuple[list[str], list[str], list[str]]:
    """Resolve a raw blend/wrapper string -> (regions, leaftypes, unmapped).

    Regions and leaftypes are de-duplicated but ordered by first appearance.
    `unmapped` holds any leftover alphabetic token not recognised as region/type/noise.
    """
    if not raw or not raw.strip():
        return [], [], []
    text_l = raw.lower()

    reg_hits, reg_spans = _claim(text_l, REGION_ALIASES)
    leaf_hits, leaf_spans = _claim(text_l, LEAFTYPE_ALIASES)

    # ordered-unique
    regions, leaftypes = [], []
    for _, r in sorted(reg_hits):
        if r not in regions:
            regions.append(r)
    for _, t in sorted(leaf_hits):
        if t not in leaftypes:
            leaftypes.append(t)

    # leftover = chars claimed by neither matcher, minus separators/noise
    claimed = sorted(reg_spans + leaf_spans)
    leftover_chars = list(text_l)
    for s, e in claimed:
        for k in range(s, e):
            leftover_chars[k] = " "
    leftover = "".join(leftover_chars)
    unmapped = []
    for tok in _SEP.split(leftover):
        tok = tok.strip()
        if tok and tok not in _NOISE and any(ch.isalpha() for ch in tok):
            unmapped.append(tok)
    return regions, leaftypes, unmapped


def region_parent(region: str) -> str | None:
    return CANON_REGION.get(region)


def leaftype_facet(lt: str) -> str:
    return CANON_LEAFTYPE.get(lt, "style")
