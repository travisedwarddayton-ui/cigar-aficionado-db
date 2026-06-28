"""RAG the identified cigar against the ~20k CA cigar database.

Matching is robust to the two real failure modes seen in testing:
  - accents: CA names are "PADRÓN" but bands/tags say "Padron" → we fold accents.
  - noisy identities: "Padron Series 2000 Maduro" mis-vectors to "Partagas Serie" →
    we anchor on the BRAND token and rank candidates by token overlap, with vector
    similarity only as a fallback when name matching finds nothing.

Cigars carry a precomputed `name_ascii` (lowercased, accent-folded). The identity vector
is computed by the caller (batched via the model-server); RAG itself does no GPU work.
"""
from __future__ import annotations

import re
import unicodedata

MIN_SIM = 0.58          # cosine floor for a vector-only fallback match
_STOP = {"series", "serie", "the", "no", "by", "de", "cigars", "cigar", "maduro",
         "natural", "robusto", "toro", "churchill", "corona"}  # weak discriminators


def fold(s: str | None) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return s.lower()


def _tokens(s: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", fold(s)) if len(t) > 1}


def best_match(graph, identity: str, vec: list[float] | None) -> dict | None:
    """Return {ca_id, name, ca_score, similarity, source} or None (honest no-match)."""
    if not identity or not identity.strip():
        return None
    itoks = _tokens(identity)
    strong = itoks - _STOP
    brand = None
    for t in re.split(r"[^a-z0-9]+", fold(identity)):
        if len(t) > 1:
            brand = t
            break

    # 1) brand-anchored token-overlap match — the cigar's NAME must START WITH the brand
    #    token (the marca), so a generic shared word ("new" in "New York") can't false-match.
    if brand:
        cands = graph.query(
            "MATCH (c:Cigar) WHERE c.name_ascii STARTS WITH $b "
            "RETURN c.ca_id, c.name, c.score, c.name_ascii LIMIT 80",
            params={"b": brand}).result_set
        best, best_score = None, 0
        for ca_id, name, ca_score, name_ascii in cands:
            ntoks = {t for t in re.split(r"[^a-z0-9]+", name_ascii or "") if len(t) > 1}
            shared = itoks & ntoks
            strong_shared = strong & ntoks
            # require the brand + at least one discriminating token to agree
            score = len(shared) + 2 * len(strong_shared)
            if score > best_score:
                best, best_score = (ca_id, name, ca_score), score
        if best and best_score >= 3:
            return {"ca_id": best[0], "name": best[1], "ca_score": best[2],
                    "similarity": None, "source": "name"}

    # 2) vector fallback
    if vec is not None:
        r = graph.query(
            "CALL db.idx.vector.queryNodes('Cigar','embedding',1,vecf32($v)) "
            "YIELD node, score RETURN node.ca_id, node.name, node.score, score",
            params={"v": vec}).result_set
        if r:
            ca_id, name, ca_score, dist = r[0]
            sim = 1 - dist
            if sim >= MIN_SIM:
                return {"ca_id": ca_id, "name": name, "ca_score": ca_score,
                        "similarity": round(sim, 3), "source": "vector"}
    return None
