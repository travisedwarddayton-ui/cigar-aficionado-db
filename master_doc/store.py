"""Mongo target for master docs: `cigar_master.products`. Idempotent upsert keyed on
`_id`; reruns that produce an identical `src_hash` skip the write."""
from __future__ import annotations

import os

from pymongo import MongoClient, UpdateOne

MONGO_URI = os.environ.get("MONGO_URI", "mongodb://127.0.0.1:27017")
DB_NAME = os.environ.get("MASTER_DB", "cigar_master")
COLL = os.environ.get("MASTER_COLL", "cigars")  # one doc per unique cigar (blend)


def get_collection():
    cli = MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)
    coll = cli[DB_NAME][COLL]
    coll.create_index("kind")
    coll.create_index("line_id")
    coll.create_index("name")
    coll.create_index("brand")
    coll.create_index("wrapper")
    coll.create_index("variants.sku")
    coll.create_index("variants.ca_id")
    coll.create_index("ratings.ca.ca_id")
    coll.create_index("provenance.src_hash")
    return coll


def existing_hashes(coll, ids: list[str]) -> dict[str, str]:
    out = {}
    for d in coll.find({"_id": {"$in": ids}}, {"provenance.src_hash": 1}):
        out[d["_id"]] = (d.get("provenance") or {}).get("src_hash")
    return out


def upsert_many(coll, docs: list[dict]) -> tuple[int, int]:
    """Returns (written, skipped). Skips docs whose src_hash already matches."""
    if not docs:
        return (0, 0)
    have = existing_hashes(coll, [d["_id"] for d in docs])
    ops, skipped = [], 0
    for d in docs:
        if have.get(d["_id"]) == d["provenance"]["src_hash"]:
            skipped += 1
            continue
        ops.append(UpdateOne({"_id": d["_id"]}, {"$set": d}, upsert=True))
    if ops:
        coll.bulk_write(ops, ordered=False)
    return (len(ops), skipped)
