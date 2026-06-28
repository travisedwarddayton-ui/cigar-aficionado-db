"""Brand (marca) extraction from a cigar's full name.

Cigar Aficionado has no brand field — `name` is the full cigar name
("HOYO DE MONTERREY EXCALIBUR No. 1"). Brand boundaries are 1-4 tokens and vary
("Cohiba" vs "Arturo Fuente" vs "Hoyo de Monterrey" vs "La Flor Dominicana"), so a
naive prefix is wrong. We use a curated longest-first marca dictionary grounded in the
actual high-frequency name prefixes, with an honest fallback to the leading token.

extract_brand(name) -> (brand, matched) ; matched=False means the dictionary missed and
we fell back to the first token (logged so the marca list can be extended).
"""
from __future__ import annotations

import re

# Canonical marcas (longest-first match wins). Grounded in the distinct-prefix scan of
# cigar_aficionado.ratings (2026-06-28). Multi-word marcas MUST precede their shorter
# collisions (e.g. "La Flor Dominicana" before "La ...").
CANON_BRANDS: list[str] = [
    # 3-4 token marcas
    "Hoyo de Monterrey", "Romeo y Julieta", "La Flor Dominicana", "La Gloria Cubana",
    "El Rey del Mundo", "Joya de Nicaragua", "Saint Luis Rey", "La Perla Habana",
    "El Rico Habano", "Sancho Panza", "Diamond Crown", "Nat Sherman", "Thomas Hinds",
    "Carlos Toraño", "Cuesta-Rey", "Daniel Marshall", "Paul Garmirian", "Puros Indios",
    "Don Tomás", "Don Diego", "Juan Clemente", "Henry Clay", "Vegas Robaina",
    "San Cristobal", "Cruz Real", "Felipe Gregorio", "La Aurora", "La Unica",
    "La Tradicion", "León Jimenes", "Te-Amo", "Sosa", "Zino", "Baccarat",
    # 2 token
    "Arturo Fuente", "Rocky Patel", "Padron", "Padrón", "Nat Sherman",
    # 2-3 token (added from fallback scan)
    "H. Upmann", "Por Larrañaga", "Santa Damiana", "Royal Jamaica", "Indian Tabac",
    "The Griffin's", "Flor de Copan", "Casa Blanca", "V Centennial", "Primo del Rey",
    "Don Lino", "Don Juan", "Don Mateo", "Cuba Aliados", "José Martí", "Las Cabrillas",
    "Jose Marti", "Ramon Allones", "El Sublimado", "Caballeros", "La Finca",
    # single-token marcas
    "Montecristo", "Partagas", "Partagás", "Cohiba", "Davidoff", "Macanudo", "Punch",
    "C.A.O.", "Ashton", "Fonseca", "Oliva", "Bolivar", "Bauza", "Bauzá", "Onyx", "Avo",
    "Griffin's", "Fuente", "Cuesta-Rey", "Bering", "Camacho", "Graycliff", "Habanos",
    "Excalibur", "Macabi", "Troya", "Licenciados", "Petrus", "Butera", "Ramon",
    "Dunhill", "Montecruz", "Bahia", "Savinelli", "Pleiades", "Tresado", "Aliados",
    "Astral", "Credo", "Belinda", "Pléiades", "Habanica", "Sosa", "Quintero",
    "Temptation", "Vueltabajo", "Carrington", "Evita", "Baccarat", "Caraway",
]

# alias (uppercased) -> canonical brand
BRAND_ALIASES: dict[str, str] = {
    "PADRON": "Padrón",
    "PARTAGAS": "Partagás",
    "FUENTE FUENTE OPUSX": "Arturo Fuente",
    "FUENTE": "Arturo Fuente",
    "DON CARLOS": "Arturo Fuente",
    "RAMON ALLONES": "Ramon Allones",
    "LEON JIMENES": "León Jimenes",
    "DON TOMAS": "Don Tomás",
    "CARLOS TORANO": "Carlos Toraño",
}

# build a longest-first lookup of uppercased surface -> canonical
_LOOKUP: list[tuple[str, str]] = sorted(
    {**{b.upper(): b for b in CANON_BRANDS}, **BRAND_ALIASES}.items(),
    key=lambda kv: len(kv[0]), reverse=True,
)

_WS = re.compile(r"\s+")


def extract_brand(name: str | None) -> tuple[str | None, bool]:
    if not name or not name.strip():
        return None, False
    up = _WS.sub(" ", name.strip().upper())
    for surf, canon in _LOOKUP:
        # match as a leading whole-token prefix
        if up == surf or up.startswith(surf + " "):
            return canon, True
    # honest fallback: leading token, title-cased
    first = name.strip().split()[0]
    return first.title(), False
