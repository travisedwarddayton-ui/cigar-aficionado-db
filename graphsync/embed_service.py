"""Shared GPU embedding service — the SINGLE owner of the Qwen3-Embedding-8B model.

Both the cigar graphsync daemon and the forum ETL call this (CA_EMBED_CLIENT=1) instead
of each loading their own 8B model, which would not fit on one 24 GB 4090 (16 GB each).
One model resident; everything else is a thin HTTP client.
"""
from __future__ import annotations

from fastapi import FastAPI
from pydantic import BaseModel

from graphsync.embedder import embed_local, get_model, EMBED_DIM, pick_device

app = FastAPI(title="Qwen-4096 embed service")


class EmbedReq(BaseModel):
    texts: list[str]
    batch_size: int = 8


@app.on_event("startup")
def _warm():
    get_model()  # load once at boot so the first request isn't slow


@app.get("/health")
def health():
    import graphsync.embedder as e
    dev = str(e._model.device) if e._model is not None else pick_device()
    return {"loaded": e._model is not None, "dim": EMBED_DIM, "device": dev}


@app.post("/embed")
def embed(req: EmbedReq):
    return {"vectors": embed_local(req.texts, req.batch_size), "dim": EMBED_DIM}
