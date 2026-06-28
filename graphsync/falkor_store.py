"""FalkorDB knowledge graph for cigar ratings — idempotent node/edge upsert + vector index.

Graph `cigar_knowledge` (localhost:6379, same native FalkorDB the other projects use).

Schema (nouns + how they connect):
  (:Cigar {ca_id, name, vitola, ring_gauge, price_usd, score, tasting_note,
           issue_date, url, document, embedding<4096>, graphed_at})
  (:Cigar)-[:FROM]->(:Origin {name})
  (:Cigar)-[:SHAPE]->(:Vitola {name})
  (:Cigar)-[:HAS_WRAPPER|:HAS_BINDER|:HAS_FILLER]->(:Leaf {name})

ca_id is the Cigar Aficionado rating id (Mongo _id) — the idempotency key.
"""
from __future__ import annotations

import os

from falkordb import FalkorDB

from .embedder import EMBED_DIM
from . import taxonomy
from . import brands

# taxonomy version — bump when the alias tables change to force a re-normalize backfill.
TAXO_VERSION = 2

# Cigar field -> (region relationship, leaftype relationship | None)
_NORM_LINKS = (
    ("country_origin", "ORIGIN_REGION", None),
    ("wrapper", "WRAPPER_REGION", "WRAPPER_TYPE"),
    ("binder", "BINDER_REGION", "BINDER_TYPE"),
    ("filler", "FILLER_REGION", "FILLER_TYPE"),
)

FALKOR_HOST = os.environ.get("FALKOR_HOST", "127.0.0.1")
FALKOR_PORT = int(os.environ.get("FALKOR_PORT", "6379"))
GRAPH_NAME = os.environ.get("CIGAR_GRAPH", "cigar_knowledge")

# Cigar-record field -> (entity label, relationship)
_LEAF_LINKS = (
    ("wrapper", "Leaf", "HAS_WRAPPER"),
    ("binder", "Leaf", "HAS_BINDER"),
    ("filler", "Leaf", "HAS_FILLER"),
)
# Scalar props copied onto the Cigar node (embedding handled separately via vecf32).
_SCALAR_FIELDS = (
    "name", "vitola", "ring_gauge", "price_usd",
    "score", "tasting_note", "issue_date", "url",
)


def get_graph():
    return FalkorDB(host=FALKOR_HOST, port=FALKOR_PORT).select_graph(GRAPH_NAME)


def ensure_schema(graph) -> None:
    """Create the vector index + range indexes. Idempotent (ignore 'already indexed')."""
    stmts = [
        f"CREATE VECTOR INDEX FOR (c:Cigar) ON (c.embedding) "
        f"OPTIONS {{dimension:{EMBED_DIM}, similarityFunction:'cosine'}}",
        "CREATE INDEX FOR (c:Cigar) ON (c.ca_id)",
        "CREATE INDEX FOR (o:Origin) ON (o.name)",
        "CREATE INDEX FOR (v:Vitola) ON (v.name)",
        "CREATE INDEX FOR (l:Leaf) ON (l.name)",
        "CREATE INDEX FOR (r:Region) ON (r.name)",
        "CREATE INDEX FOR (t:LeafType) ON (t.name)",
        "CREATE INDEX FOR (b:Brand) ON (b.name)",
    ]
    for s in stmts:
        try:
            graph.query(s)
        except Exception as e:
            if "already" not in str(e).lower():
                raise


def upsert_cigar(graph, doc: dict, document: str, vec: list[float], graphed_at: str) -> None:
    """MERGE one cigar + its entity links. Idempotent on ca_id."""
    ca_id = int(doc["_id"])
    props = {k: doc.get(k) for k in _SCALAR_FIELDS if doc.get(k) is not None}
    props["document"] = document
    if doc.get("name"):  # accent-folded name for robust RAG matching from photos/tags
        import unicodedata
        props["name_ascii"] = unicodedata.normalize(
            "NFKD", doc["name"]).encode("ascii", "ignore").decode().lower()

    graph.query(
        "MERGE (c:Cigar {ca_id:$id}) "
        "SET c += $props, c.embedding = vecf32($vec), c.graphed_at = $ts",
        params={"id": ca_id, "props": props, "vec": vec, "ts": graphed_at},
    )

    if doc.get("country_origin"):
        graph.query(
            "MATCH (c:Cigar {ca_id:$id}) MERGE (o:Origin {name:$n}) MERGE (c)-[:FROM]->(o)",
            params={"id": ca_id, "n": doc["country_origin"]},
        )
    if doc.get("vitola"):
        graph.query(
            "MATCH (c:Cigar {ca_id:$id}) MERGE (v:Vitola {name:$n}) MERGE (c)-[:SHAPE]->(v)",
            params={"id": ca_id, "n": doc["vitola"]},
        )
    for field, label, rel in _LEAF_LINKS:
        val = doc.get(field)
        if val:
            graph.query(
                f"MATCH (c:Cigar {{ca_id:$id}}) MERGE (l:{label} {{name:$n}}) "
                f"MERGE (c)-[:{rel}]->(l)",
                params={"id": ca_id, "n": val},
            )

    # explode raw blends into the canonical taxonomy (Region/LeafType nodes + edges)
    normalize_cigar(graph, doc)


def normalize_cigar(graph, doc: dict) -> list[str]:
    """Explode raw blend strings into canonical Region/LeafType nodes + typed edges.

    Non-destructive: raw (:Leaf) edges from upsert_cigar are left intact for provenance.
    Idempotent: all MERGE. Returns any unmapped tokens (for logging — never silently dropped).
    """
    ca_id = int(doc["_id"])
    unmapped_all: list[str] = []

    # brand (marca) extracted from the full cigar name
    brand, matched = brands.extract_brand(doc.get("name"))
    if brand:
        graph.query(
            "MATCH (c:Cigar {ca_id:$id}) MERGE (b:Brand {name:$n}) "
            "SET b.curated = coalesce(b.curated, false) OR $m "
            "MERGE (c)-[:MADE_BY]->(b)",
            params={"id": ca_id, "n": brand, "m": bool(matched)},
        )

    for field, region_rel, type_rel in _NORM_LINKS:
        regions, leaftypes, unmapped = taxonomy.parse_component(doc.get(field))
        unmapped_all.extend(f"{field}:{u}" for u in unmapped)

        for name in regions:
            parent = taxonomy.region_parent(name)
            graph.query(
                f"MATCH (c:Cigar {{ca_id:$id}}) MERGE (r:Region {{name:$n}}) "
                f"MERGE (c)-[:{region_rel}]->(r)",
                params={"id": ca_id, "n": name},
            )
            if parent:
                graph.query(
                    "MERGE (r:Region {name:$n}) MERGE (p:Region {name:$p}) "
                    "MERGE (r)-[:PART_OF]->(p)",
                    params={"n": name, "p": parent},
                )
        if type_rel:
            for lt in leaftypes:
                graph.query(
                    f"MATCH (c:Cigar {{ca_id:$id}}) "
                    f"MERGE (t:LeafType {{name:$n}}) SET t.facet=$f "
                    f"MERGE (c)-[:{type_rel}]->(t)",
                    params={"id": ca_id, "n": lt, "f": taxonomy.leaftype_facet(lt)},
                )

    graph.query(
        "MATCH (c:Cigar {ca_id:$id}) SET c.normalized_taxo=$v",
        params={"id": ca_id, "v": TAXO_VERSION},
    )
    return unmapped_all


def node_count(graph) -> int:
    r = graph.query("MATCH (c:Cigar) RETURN count(c)")
    return r.result_set[0][0] if r.result_set else 0


def search(graph, vec: list[float], k: int = 5):
    """Cosine nearest cigars to a query vector. Returns [(ca_id, name, score)]."""
    r = graph.query(
        "CALL db.idx.vector.queryNodes('Cigar','embedding',$k,vecf32($v)) "
        "YIELD node, score RETURN node.ca_id, node.name, score ORDER BY score",
        params={"k": k, "v": vec},
    )
    return r.result_set
