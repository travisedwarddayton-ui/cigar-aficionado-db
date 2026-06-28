"""Swapping GPU model-server — the single GPU owner.

Holds EITHER the Qwen3-Embedding-8B text embedder OR the Qwen2.5-VL vision model
(they don't co-fit on one 24 GB 4090), swapping on demand. A lock serializes model
ops + swaps. Clients (cig-sync daemon, forum ETL) batch their calls so a whole
text run or a whole image run happens before a swap → minimal thrashing.

Endpoints:
  POST /embed   {texts, batch_size}              -> {vectors, dim}
  POST /vision  {images:[path...], prompt?}      -> {results:[{...}]}
  GET  /health                                   -> {current, dim}
"""
from __future__ import annotations

import threading

from fastapi import FastAPI
from pydantic import BaseModel

import graphsync.embedder as E
import graphsync.vision as V

app = FastAPI(title="Cigar GPU model-server (embed ⇄ vision)")

_lock = threading.Lock()
_current: str | None = None   # "embed" | "vision" | None


def _ensure(kind: str):
    """Make `kind` the resident model, unloading the other first."""
    global _current
    if _current == kind:
        return
    if _current == "embed":
        E.unload_model()
    elif _current == "vision":
        V.unload_vlm()
    if kind == "embed":
        E.get_model()
    elif kind == "vision":
        V.load_vlm()
    _current = kind


class EmbedReq(BaseModel):
    texts: list[str]
    batch_size: int = 8


class VisionReq(BaseModel):
    images: list[str]
    prompt: str | None = None


@app.on_event("startup")
def _warm():
    with _lock:
        _ensure("embed")     # default to the embedder (the high-frequency workload)


@app.get("/health")
def health():
    return {"current": _current, "dim": E.EMBED_DIM}


@app.post("/embed")
def embed(req: EmbedReq):
    with _lock:
        _ensure("embed")
        return {"vectors": E.embed_local(req.texts, req.batch_size), "dim": E.EMBED_DIM}


@app.post("/vision")
def vision(req: VisionReq):
    with _lock:
        _ensure("vision")
        prompt = req.prompt or V.CIGAR_PROMPT
        results = []
        for path in req.images:
            try:
                results.append({"image": path, **V.read_image(path, prompt)})
            except Exception as e:
                results.append({"image": path, "error": str(e)[:200]})
        return {"results": results}
