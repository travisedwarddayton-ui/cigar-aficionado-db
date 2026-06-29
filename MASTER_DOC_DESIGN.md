# Master Cigar Document — Design Ledger

Status: building (2026-06-29). Owner: Travis. This file is the contract; chat is scratch.

## Goal
One denormalized **document per unique cigar** that consolidates every data element
scattered across the two FalkorDB graphs + the raw Mongo crawl store, so the app reads
one document instead of federating 5 stores at request time.

## Grain & identity  (decision 2026-06-29: a "unique cigar" = a BLEND = line + wrapper)
Sizes (vitolas) are **variants inside** the one doc; CA reviews across sizes/years roll up.

- **Catalog cigars — STRUCTURAL identity `(LineId, wrapper)`.** The `cigarscanner` Line
  nodes already cluster a blend's sizes correctly (`Line.LineId`; `Line.Name` is null/unused);
  a line is split by wrapper (398 lines span >1 wrapper). `_id = "blend:{LineId}:{wrapper}"`,
  `kind="catalog"`. No fuzzy parsing. Blend name = longest common word-prefix of its variants.
  > NOTE: the catalog `Brand` node is the FACTORY (e.g. "Abam S.A."), not the consumer brand —
  > unusable for identity. Brand is best-effort from the blend-name prefix.
- **CA-only cigars — DERIVED identity `(name-minus-year/packaging, wrapper)`.** CA ratings
  with no matched catalog product, clustered GLOBALLY. Deliberately CONSERVATIVE: vitolas are
  KEPT in the key (for Cuban/traditional lines the vitola IS the product), only trailing
  year/number/packaging noise is stripped, so re-reviews of the identical cigar across years
  collapse but distinct cigars never fuse. `_id = "ca:{slug}:{wrapper}"`, `kind="ca_only"`.
  Under-merging is the chosen error (a blend may appear as a few size-docs) — never over-merge.
- **Completeness: every valid CA rating appears in exactly one cigar doc** (verified 0 missing).
  As CA→product match coverage rises (re-running `entity_resolution.py`), reruns migrate
  ratings from `ca_only` into the catalog cigar's variants.

## This is a projection, not a new source of truth
The graphs + `cigar_aficionado.ratings` remain authoritative. The master collection is a
**materialized view rebuilt idempotently** from them. Safe to drop and rebuild any time.

## Source map (grounded, verified 2026-06-29)
| Element | Source |
|---|---|
| product meta (name, desc, ring, length, prices, brand, line, origin, wrapper, shade, strength, vitola) | `cigarscanner` `:6385` Product + rels |
| user ratings (AvgRating, RatingCount) | `cigarscanner` Product |
| images + Qwen2.5-VL vision (motifs/colors/types, READS_BAND) | `cigarscanner` `(p)-[:HAS_IMAGE]->(:Image)` + Image vision rels |
| taste profile (notes, families, weights → radar) | `cigarscanner` `(p)-[:TASTES_OF]->(:FlavorNote)-[:IN_FAMILY]->(:FlavorFamily)` |
| social posts | `cigarscanner` `(:SocialPost)-[:ABOUT]->(p)` |
| forum culture | `cigarscanner` `(p)-[:MADE_BY]->(:Brand)<-[:MENTIONS_BRAND]-(:CulturePost)` |
| CA review (score, tasting note, issue, publication, taxonomy) | crosswalk `p.ca_id` → Mongo `cigar_aficionado.ratings._id` (richest raw) |
| comments | Mongo `cigar_aficionado.post_comments` keyed `cigarscanner-social:{SocialPost}` |

The CA↔product crosswalk is **ground-truthed off the graph** (`p.ca_id`), which
`entity_resolution.py` writes (embedding kNN in shared Qwen3-Embedding-8B space).
Master build does **not** itself match; it consumes whatever is linked. Lifting coverage
is the separate (GPU) step of re-running `entity_resolution.py`.

## Output collection
`cigar_master.cigars` (Mongo) — one doc per unique cigar. New DB, separate from the raw
`cigar_aficionado` crawl. Indexes: `kind`, `line_id`, `name`, `brand`, `wrapper`,
`variants.sku`, `variants.ca_id`, `ratings.ca.ca_id`, `provenance.src_hash`.
(The earlier per-SKU `cigar_master.products` collection is SUPERSEDED and was dropped.)

## Built 2026-06-29 (verified)
13,730 unique cigars = 5,539 catalog (1,511 with CA reviews, 3,727 with images) + 8,191
CA-only; 7,595 multi-size. Coverage: 20,670/20,670 valid ratings present (0 missing),
including all 10,392 of today's crawl (2,703 on catalog products + 7,689 CA-only).

## Pipeline (LangGraph spine — `master_doc/build_graph.py`)
```
load_indexes → discover_lines → assemble_catalog ─(loop until none)─┐
                                                                     ↓
                            build_ca_only_blends → report → END
```
- **load_indexes**: comments index (post_id→comments), linked ca_id set, Mongo ratings
  lookup for all linked ca_ids.
- **discover_lines**: next batch of LineIds by ordered cursor (`LineId >`).
- **assemble_catalog**: fetch the batch's products + scoped subgraph, group by
  `(LineId, wrapper)`, merge sizes→variants + images/taste/social/forum + rolled-up CA
  reviews, upsert.
- **build_ca_only_blends**: pull ALL unlinked valid ratings from Mongo (so today's crawl is
  included), cluster globally by derived key, upsert one doc per unique CA cigar.
- **report**: counts + multi-size + fails closed if zero catalog cigars.

Modules: `blendkey.py` (identity/normalization), `sources.py` (scoped graph/Mongo reads),
`assemble.py` (merge → doc), `store.py` (Mongo upsert), `build_graph.py` (spine).

## Invariants (the 8 hard rules)
1. **Idempotent** — upsert by `_id`; `provenance.src_hash` makes reruns converge.
2. **Scalable** — batched by ProductId cursor (no global scans that time out); resumable.
3. **Modular** — `sources.py` (reads) / `assemble.py` (merge) / `store.py` (Mongo) / `build_graph.py` (spine).
4. **LangGraph-first** — the spine is a `StateGraph`, not a script.
5. **No bandaids** — no per-product fan-out queries; no hardcoded ids; full rebuild safe.
6. **Grounded** — every field traces to a listed source; nothing invented. `ca_only`
   keeps completeness honest instead of silently dropping unmatched ratings.
7. **Operationalised** — `run_master_doc.sh` launcher + flock; report logged.
8. **Provenance** — every doc carries `provenance{sources, built_at, src_hash, ca_match}`.

## Doc schema (one per unique cigar)
```jsonc
{
  "_id": "blend:{LineId}:{wrapper}",     // or "ca:{slug}:{wrapper}"
  "kind": "catalog" | "ca_only",
  "line_id": 44413,                       // null for ca_only
  "name": "Diamond Crown Maximus", "brand": "...", "wrapper": "...",
  "origin": "...", "strength": "...",     // modal across variants
  "variants": [ { "sku","name","vitola","ring_gauge","length",
                  "price_single","price_box","user_rating":{"avg","count"},
                  "ca_id","ca_score" } ],          // one per size
  "ratings": {
     "ca": [ { "ca_id","score","tasting_note","issue_date","publication","url",
               "vitola","price_usd","origin","wrapper","binder","filler" } ],  // all sizes/years
     "users": { "avg": float, "count": int }       // aggregated across variants
  },
  "taste_profile": { "notes":[{"note","family","weight"}], "radar":[{"family","value"}] },
  "images": [ { "url","local_path","kind",
                "vision": {"motifs":[],"colors":[],"types":[],"reads_band":bool} } ],
  "reviews": { "ca_notes":[...], "forum":[{"author","text","thread","source"}] },
  "social_posts": [ {"key","author","text","image","source","posted_at"} ],
  "comments": [ {"text","author","ts","on_post"} ],
  "provenance": { "sources":[...], "built_at":iso, "src_hash":"...",
                  "n_variants":int, "n_ca":int, "identity":"...",
                  "ca_match": {"linked":bool,"method":"..."} }
}
```
Embeddings and the dynamic "similar" rail are intentionally NOT denormalized (they live
in the graph vector index; cheap to query live, expensive/stale to copy).
