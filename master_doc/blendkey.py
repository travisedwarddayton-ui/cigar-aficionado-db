"""Canonical identity for a "unique cigar" = a blend (brand+line+wrapper), sizes as
variants.

Catalog side: identity is STRUCTURAL — (LineId, wrapper). The cigarscanner Line nodes
already cluster sizes of a blend correctly; we only split a line by wrapper. No fuzzy
parsing needed there; the blend *name* is the longest common word-prefix of its variants.

CA-only side (ratings with no matched catalog product): no LineId exists, so identity is
derived — strip the trailing size token(s) off the rating name and pair with wrapper. This
is best-effort (size names are an open vocabulary) and is recorded as such in provenance.
"""
from __future__ import annotations

import re

# Size/vitola vocabulary for stripping trailing size tokens off CA rating names.
# Catalog Vitola nodes + the common brand-size words observed in the catalog name tails.
_SIZE_WORDS = {
    "robusto", "toro", "churchill", "corona", "lonsdale", "panatela", "panetela",
    "perfecto", "torpedo", "pyramid", "pyramide", "piramide", "piramides", "belicoso",
    "lancero", "gordo", "gorda", "gigante", "grande", "grand", "presidente", "magnum",
    "diadema", "culebra", "rothschild", "cigarillo", "cigarillos", "double", "petit",
    "extra", "long", "short", "slim", "small", "giant", "doble", "especial", "fino",
    "breva", "nub", "tubo", "tubos", "tube", "tin", "tins", "box", "sampler", "no",
    "n", "viaje", "reserva", "anejo", "maduro", "natural", "claro", "oscuro", "habano",
    "connecticut", "sun", "grown", "shade", "broadleaf", "cameroon", "sumatra",
}
_SIZE_PHRASES = ("double corona", "petit corona", "corona extra", "corona gorda",
                 "corona grande", "long corona", "short panatela", "slim panatela",
                 "small panatela", "long panatela", "giant corona", "toro grande")


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-") or "none"


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def common_prefix_name(names: list[str]) -> str:
    """Blend display name = longest common leading word-run across the variant names.
    Falls back to the shortest name if there's no shared prefix."""
    names = [n for n in names if n]
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    toks = [n.split() for n in names]
    pref = []
    for col in zip(*toks):
        first = col[0]
        if all(t.lower() == first.lower() for t in col):
            pref.append(first)
        else:
            break
    if pref:
        return " ".join(pref)
    return min(names, key=len)


def strip_size_tail(name: str) -> str:
    """Drop trailing size/vitola/number tokens to expose the blend base name."""
    n = (name or "").strip()
    low = n.lower()
    for ph in _SIZE_PHRASES:
        if low.endswith(ph):
            n = n[: -len(ph)].strip()
            low = n.lower()
    toks = n.split()
    while toks:
        t = toks[-1].lower().strip(".#")
        if t in _SIZE_WORDS or re.fullmatch(r"[#]?\d+[a-z]?", t) or t in ("ii", "iii", "iv"):
            toks.pop()
            continue
        break
    return " ".join(toks) if toks else n


_NOISE_TAIL = {"tin", "tins", "tubo", "tubos", "tube", "box", "sampler", "pack", "ec"}


def ca_blend_base(name: str) -> str:
    """Conservative CA identity: keep the full name (vitola included — for Cuban/traditional
    cigars the vitola IS the product), stripping only trailing year/number/packaging NOISE so
    re-reviews of the SAME cigar across years collapse but distinct sizes stay distinct.
    Under-merging here is deliberate: never fuse two genuinely different cigars."""
    toks = (name or "").split()
    while toks:
        t = toks[-1].lower().strip(".#")
        if t in _NOISE_TAIL or re.fullmatch(r"\d{2,4}", t):
            toks.pop()
            continue
        break
    return " ".join(toks) if toks else (name or "")


def ca_blend_key(name: str, wrapper: str) -> tuple[str, str]:
    return (norm(ca_blend_base(name)), norm(wrapper))


def ca_blend_id(name: str, wrapper: str) -> str:
    return f"ca:{slug(ca_blend_base(name)) or 'unknown'}:{slug(wrapper)}"


def catalog_blend_id(line_id, wrapper: str) -> str:
    return f"blend:{line_id}:{slug(wrapper)}"
