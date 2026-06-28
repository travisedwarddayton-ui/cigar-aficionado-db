"""Qwen2.5-VL image understanding — read the cigar in a post photo.

Swap-friendly: load_vlm() / unload_vlm() so the GPU model-server can hold EITHER the
8B text embedder OR this VLM (they don't co-fit on one 24 GB 4090). The VLM identifies
the cigar from the band/shape → that text is RAG'd against the ~20k CA cigar DB to pull
the real product details.
"""
from __future__ import annotations

import json
import os
import re

os.environ.setdefault("HF_HOME", "/mnt/projects/cache/huggingface")

MODEL = os.environ.get("CA_VLM_MODEL", "Qwen/Qwen2.5-VL-7B-Instruct")

_model = None
_proc = None

CIGAR_PROMPT = (
    "You are a cigar expert examining a photo. Identify the cigar being smoked. "
    "Read any text on the band/ring. Return ONLY a JSON object with keys: "
    '"brand" (manufacturer or marca, null if unreadable), "line" (the specific blend/line, '
    'null if unknown), "vitola" (shape e.g. Robusto/Toro/Churchill, null if unclear), '
    '"wrapper_shade" (e.g. Connecticut/Natural/Maduro/Oscuro), "setting" (where it is, '
    'e.g. lounge/outdoor/desk/car), "confidence" (0.0-1.0 that the brand is correct), '
    'and "summary" (one vivid sentence describing the cigar and moment). '
    "If no cigar is visible, set brand and line to null."
)


def load_vlm():
    global _model, _proc
    if _model is None:
        from transformers import Qwen2_5_VLForConditionalGeneration, AutoProcessor
        import torch
        _model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
            MODEL, torch_dtype=torch.float16, device_map="cuda")
        _proc = AutoProcessor.from_pretrained(MODEL)
        print(f"[vision] loaded {MODEL}")
    return _model, _proc


def unload_vlm():
    global _model, _proc
    import gc
    import torch
    _model = None
    _proc = None
    gc.collect()
    torch.cuda.empty_cache()
    print("[vision] unloaded VLM, GPU freed")


def is_loaded() -> bool:
    return _model is not None


def _extract_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {"raw": text.strip()[:300]}
    try:
        return json.loads(m.group(0))
    except Exception:
        return {"raw": text.strip()[:300]}


def read_image(path: str, prompt: str = CIGAR_PROMPT, max_new_tokens: int = 256) -> dict:
    """Run the VLM on one image → parsed dict (brand/line/vitola/.../summary)."""
    from qwen_vl_utils import process_vision_info
    model, proc = load_vlm()
    msgs = [{"role": "user", "content": [
        {"type": "image", "image": path},
        {"type": "text", "text": prompt}]}]
    text = proc.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    imgs, vids = process_vision_info(msgs)
    inputs = proc(text=[text], images=imgs, videos=vids,
                  padding=True, return_tensors="pt").to("cuda")
    out = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False)
    trimmed = [o[len(i):] for i, o in zip(inputs.input_ids, out)]
    decoded = proc.batch_decode(trimmed, skip_special_tokens=True)[0]
    return _extract_json(decoded)


def vision_remote(images: list[str], prompt: str | None = None) -> list[dict]:
    """Run the VLM via the shared model-server (so we never load it in the client)."""
    if not images:
        return []
    import json
    import urllib.request
    from graphsync.embedder import EMBED_SERVICE_URL
    body = {"images": images}
    if prompt:
        body["prompt"] = prompt
    req = urllib.request.Request(
        EMBED_SERVICE_URL + "/vision",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=1200) as r:
        return json.loads(r.read())["results"]


def identity_string(meta: dict, cigar_hint: str | None = None) -> str:
    """RAG query for the cigar. The app's explicit tag is ground truth → use it alone
    when present (cleanest); only fall back to the VLM's band read when untagged."""
    if cigar_hint and cigar_hint.strip():
        return cigar_hint.strip()
    parts = []
    for k in ("brand", "line", "vitola", "wrapper_shade"):
        v = meta.get(k)
        if v and str(v).lower() not in ("null", "none", ""):
            parts.append(str(v))
    return " ".join(parts).strip()


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:]:
        print(f"--- {os.path.basename(p)}")
        print(json.dumps(read_image(p), indent=2, ensure_ascii=False))
