"""End-to-end serial pipeline: download + transcribe videos in chunks, and ENRICH each chunk
(per-cigar commentary attribution) as soon as it's ready — alternating the single GPU between
Whisper and the Qwen3-30B LLM.

  loop:
    [GPU=Whisper]  download+transcribe a chunk of N videos (download_serial, blocking)
    [GPU=vLLM]     run commentary_graph on the newly-transcribed videos (EXTRACT+MAP)
  until the channel is exhausted.

Clustering + the sentiment analytic stay as a final corpus pass (run separately at the end).

Run:  PATH=$HOME/.deno/bin:$PATH .venv/bin/python -m youtube.pipeline_serial
Env:  YT_CHUNK (videos per transcribe burst, default 25)
"""
from __future__ import annotations

import os
import subprocess
import time

import requests
from pymongo import MongoClient

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(HERE)
PY = PROJ + "/.venv/bin/python"
CHUNK = os.environ.get("YT_CHUNK", "25")
VLLM_SH = "/mnt/projects/dev/local-llm-server/serve.sh"
YT = MongoClient("mongodb://127.0.0.1:27017").cigar_master.youtube
ENV = {**os.environ, "HF_HOME": "/mnt/projects/cache/huggingface",
       "PATH": os.path.expanduser("~/.deno/bin") + ":" + os.environ.get("PATH", "")}


def _vllm_up():
    try:
        return requests.get("http://127.0.0.1:8000/v1/models", timeout=3).ok
    except Exception:
        return False


def _stop_vllm():
    subprocess.run("pid=$(ss -ltnp 2>/dev/null | grep ':8000' | grep -oP 'pid=\\K[0-9]+' | head -1);"
                   " [ -n \"$pid\" ] && kill $pid", shell=True)
    for _ in range(20):
        if not _vllm_up():
            break
        time.sleep(2)
    time.sleep(4)


def _start_vllm():
    if _vllm_up():
        return
    subprocess.Popen(["bash", VLLM_SH], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(40):
        if _vllm_up():
            time.sleep(2)
            return
        time.sleep(5)


def _transcribed():
    return YT.count_documents({"transcript": {"$ne": ""}})


def main():
    rounds = 0
    while True:
        rounds += 1
        before = _transcribed()
        # ---- GPU = Whisper: download + transcribe one chunk ----
        _stop_vllm()
        print(f"[pipeline] round {rounds}: transcribing chunk (had {before})", flush=True)
        subprocess.run([PY, "-m", "youtube.download_serial"],
                       env={**ENV, "YT_CHUNK": CHUNK, "SERIAL_DELAY": "8"})
        after = _transcribed()
        got = after - before
        print(f"[pipeline] round {rounds}: +{got} transcribed (total {after})", flush=True)
        # ---- GPU = vLLM: attribute commentary for the new transcripts ----
        if after > before:
            _start_vllm()
            print(f"[pipeline] round {rounds}: enriching commentary", flush=True)
            subprocess.run([PY, "-m", "youtube.commentary_graph"], env=ENV)
        if got == 0:
            print("[pipeline] no new videos — download complete/stuck. DONE.", flush=True)
            break
    print(f"[pipeline] FINISHED at {_transcribed()} transcribed. "
          f"Run clustering + comment_analytics for the corpus-level passes.", flush=True)


if __name__ == "__main__":
    main()
