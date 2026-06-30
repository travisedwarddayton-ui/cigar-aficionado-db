#!/usr/bin/env bash
# Combined enrichment across ALL channels (Cigars Daily + Cigar Vault, 641 videos), juggling
# the single GPU: commentary (vLLM) -> map-fallback/cluster/cigar-embed (embed) -> themes+
# sentiment (vLLM) -> steady state (embed service up for semantic search + daemons).
set -uo pipefail
cd /mnt/projects/dev/cigar-aficionado-db
export HOME=/home/deathstar HF_HOME=/mnt/projects/cache/huggingface
export PATH="$HOME/.deno/bin:$PATH"
PY=.venv/bin/python
VLLM=/mnt/projects/dev/local-llm-server/serve.sh

stop_vllm(){ p=$(ss -ltnp 2>/dev/null|grep ':8000'|grep -oP 'pid=\K[0-9]+'|head -1); [ -n "${p:-}" ]&&kill "$p"; for i in $(seq 1 20);do curl -s -m3 localhost:8000/v1/models >/dev/null 2>&1||break; sleep 2; done; sleep 3; }
start_vllm(){ curl -s -m3 localhost:8000/v1/models >/dev/null 2>&1 && return; nohup bash "$VLLM" >/dev/null 2>&1 & for i in $(seq 1 45);do curl -s -m3 localhost:8000/v1/models >/dev/null 2>&1 && { sleep 2; return; }; sleep 5; done; }
stop_embed(){ p=$(ss -ltnp 2>/dev/null|grep ':8078'|grep -oP 'pid=\K[0-9]+'|head -1); [ -n "${p:-}" ]&&kill "$p"; sleep 5; }
start_embed(){ curl -s -m3 localhost:8078/health >/dev/null 2>&1 && return; nohup bash run_embed_service.sh >/dev/null 2>&1 & for i in $(seq 1 45);do curl -s -m3 localhost:8078/health >/dev/null 2>&1 && { sleep 2; return; }; sleep 5; done; }

echo "[finish] Phase1: commentary extract+map (vLLM)"
$PY -c "from pymongo import MongoClient; n=MongoClient().cigar_master.video_attribution.delete_many({}).deleted_count; print('cleared video_attribution',n)"
stop_embed; start_vllm
CA_EMBED_CLIENT=1 $PY -m youtube.commentary_graph || true

echo "[finish] Phase2: embedding-fallback + re-cluster + cigar re-embed (embed service)"
stop_vllm; start_embed
CA_EMBED_CLIENT=1 $PY -c "from youtube.commentary_graph import run_map_only; run_map_only()" || true
CA_EMBED_CLIENT=1 $PY -m youtube.commentary_cluster || true
CIGAR_RAW_CAP=4000 CIGAR_FORCE_REEMBED=1 CA_EMBED_CLIENT=1 $PY -m graph_layer.build_graph || true

echo "[finish] Phase3: theme labels + sentiment radar (vLLM)"
stop_embed; start_vllm
$PY -c "from youtube.commentary_cluster import label_themes_llm; label_themes_llm()" || true
CA_EMBED_CLIENT=1 $PY -m youtube.comment_analytics --force || true

echo "[finish] Phase4: steady state — embed service up (semantic search + freshness daemons)"
stop_vllm; start_embed
nohup bash run_sync_layer.sh >/dev/null 2>&1 &
nohup bash run_vision_loop.sh >/dev/null 2>&1 &
echo "[finish] ALL_DONE"
