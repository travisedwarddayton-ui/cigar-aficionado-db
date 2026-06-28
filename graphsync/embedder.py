"""Qwen3-Embedding-8B (4096-dim) embedder + cigar-record → document text.

Same model/pattern hivemind uses (SentenceTransformer, normalize_embeddings=True).
Device is auto-selected: CUDA only if the 4090 has real headroom (the vLLM Instruct
model usually occupies it), otherwise CPU (60 GB RAM, fp32). Override with CA_EMBED_DEVICE.
"""
from __future__ import annotations

import os
import subprocess

# Weights live on the project drive, not the home HF cache.
os.environ.setdefault("HF_HOME", "/mnt/projects/cache/huggingface")

MODEL_NAME = "Qwen/Qwen3-Embedding-8B"
EMBED_DIM = 4096
# Free VRAM (MiB) required before we dare put the 8B embedder on the GPU.
_CUDA_MIN_FREE_MIB = 18000

_model = None  # lazy singleton — load once per process, reuse across batches


def _free_vram_mib() -> int:
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            text=True, timeout=5,
        )
        return int(out.strip().splitlines()[0])
    except Exception:
        return 0


def pick_device() -> str:
    dev = os.environ.get("CA_EMBED_DEVICE")
    if dev:
        return dev
    return "cuda" if _free_vram_mib() >= _CUDA_MIN_FREE_MIB else "cpu"


def get_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        import torch

        device = pick_device()
        dtype = torch.float32 if device == "cpu" else torch.float16
        _model = SentenceTransformer(
            MODEL_NAME, device=device,
            model_kwargs={"torch_dtype": dtype},
            processor_kwargs={"padding_side": "left"},
        )
        assert _model.get_sentence_embedding_dimension() == EMBED_DIM, "expected 4096-dim"
        print(f"[embedder] loaded {MODEL_NAME} device={device} dtype={dtype} dim={EMBED_DIM}")
    return _model


def unload_model():
    """Free the embedder from GPU so a VLM can take the card (model-swap)."""
    global _model
    import gc
    import torch
    _model = None
    gc.collect()
    torch.cuda.empty_cache()
    print("[embedder] unloaded, GPU freed")


def build_document(doc: dict) -> str:
    """Compose the retrievable text for one cigar record. Skips missing fields."""
    name = (doc.get("name") or "").strip()
    lines: list[str] = []
    if name:
        lines.append(name + ".")

    shape = []
    if doc.get("vitola"):
        shape.append(str(doc["vitola"]))
    if doc.get("ring_gauge"):
        shape.append(f"{doc['ring_gauge']} ring gauge")
    if shape:
        lines.append("Shape: " + ", ".join(shape) + ".")

    if doc.get("country_origin"):
        lines.append(f"Origin: {doc['country_origin']}.")

    blend = []
    for fld, label in (("wrapper", "wrapper"), ("binder", "binder"), ("filler", "filler")):
        if doc.get(fld):
            blend.append(f"{label} {doc[fld]}")
    if blend:
        lines.append("Blend: " + "; ".join(blend) + ".")

    meta = []
    if doc.get("score") is not None:
        meta.append(f"Cigar Aficionado score {doc['score']}")
    if doc.get("price_usd") is not None:
        meta.append(f"${doc['price_usd']}")
    if doc.get("issue_date"):
        meta.append(str(doc["issue_date"]))
    if meta:
        lines.append(", ".join(meta) + ".")

    if doc.get("tasting_note"):
        lines.append("Tasting notes: " + str(doc["tasting_note"]).strip())

    return "\n".join(lines).strip()


def embed_local(texts: list[str], batch_size: int = 8) -> list[list[float]]:
    """Embed in-process with the loaded model (the embed_service uses this)."""
    if not texts:
        return []
    model = get_model()
    vecs = model.encode(
        texts, batch_size=batch_size, normalize_embeddings=True,
        show_progress_bar=False, convert_to_numpy=True,
    )
    return [v.astype("float32").tolist() for v in vecs]


# URL of the shared GPU embedding service (single 8B owner). Clients set CA_EMBED_CLIENT=1.
EMBED_SERVICE_URL = os.environ.get("EMBED_SERVICE_URL", "http://127.0.0.1:8078")


def embed_remote(texts: list[str], batch_size: int = 8) -> list[list[float]]:
    """Embed via the shared embed_service (so we never load a 2nd 8B model on the GPU)."""
    if not texts:
        return []
    import json
    import urllib.request
    req = urllib.request.Request(
        EMBED_SERVICE_URL + "/embed",
        data=json.dumps({"texts": texts, "batch_size": batch_size}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read())["vectors"]


def embed_texts(texts: list[str], batch_size: int = 8) -> list[list[float]]:
    """Return L2-normalized 4096-dim vectors. Routes to the shared GPU service when this
    process is a client (CA_EMBED_CLIENT=1), else embeds locally. This is what every
    pipeline (graphsync daemon, forum ETL) calls — guaranteeing one model on the GPU."""
    if os.environ.get("CA_EMBED_CLIENT") == "1":
        return embed_remote(texts, batch_size)
    return embed_local(texts, batch_size)
