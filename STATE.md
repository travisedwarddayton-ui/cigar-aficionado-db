# STATE — cigar-aficionado-db

Resumable state. Chat is scratch; this + DESIGN.md are truth.

## Phase: P10 CREATE-POST (upload + record) (2026-06-29 ~00:00) — live

User-generated posts with image/video upload and in-browser recording.

- **Backend** (`webapp/server.py`): `POST /api/post` (multipart caption + image/video file).
  Saves to `uploads/` (served at `/uploads`), ffmpeg poster frame for video, creates
  `(:Post {source:'user', media_type, image|video, poster, ingested_at, vlm_done:false})`,
  embeds the caption via the model-server (`run_web.sh` now exports CA_EMBED_CLIENT=1).
  `python-multipart` installed. `queries.create_user_post()`.
- **Composer UI** (`static/`): ＋Post button → modal: caption + **Upload photo/video** OR
  **Record** (getUserMedia + MediaRecorder → webm, "hit record/stop/post"). Works over the
  HTTPS tunnel/localhost (camera needs secure context). Feed renders `<video controls>` for
  video posts, source-aware media URLs (`/uploads/` for user, `/media/` for social). User
  posts badged "you" (gold).
- **Vision enrichment of user posts:** `vision_etl.MEDIA_DIRS` resolves path by source, so
  uploaded photos (and video poster frames) get the same VLM→RAG→AI-profile treatment.
- **NOTE:** cleaned up 114 future-dated `ingested_at` values left by screenshot-surfacing during
  dev — feed now orders by real ingestion time. Video VLM = poster-frame only (full video
  understanding = TODO). Auth still single-user ("me"); public tunnel is unauthenticated.

## Phase: P9 VISION (VLM → RAG → AI SUMMARY) + SWAPPING GPU SERVER (2026-06-28 ~22:50) — live

Post photos read by a VLM, the cigar RAG'd against the CA DB, an AI summary on each post.

- **Swapping GPU model-server** (`graphsync/embed_service.py`, :8078): single GPU owner holding
  EITHER Qwen3-Embedding-8B OR Qwen2.5-VL-7B, swap on demand (threading.Lock serializes; clients
  batch). Endpoints `/embed`, `/vision` (image batch), `/health`. `embedder.unload_model()` +
  `vision.unload_vlm()` (del+empty_cache). Validated swap both ways; one model resident at a time.
- **`graphsync/vision.py`**: Qwen2.5-VL-7B-Instruct (fp16, ~16GB; weights downloaded; deps torchvision
  + qwen-vl-utils + accelerate). `read_image()` → JSON (brand/line/vitola/wrapper/setting/confidence/
  summary). `vision_remote()` client + `identity_string()` (prefers the app's Cigar tag, else VLM read).
  **VALIDATED:** reads clear bands accurately, hallucinates blurry ones → so RAG-gate, don't trust blindly.
- **`forum_etl/rag.py`**: RAG the identity against the CA DB. Accent-fold (`PADRÓN`→`padron`,
  `name_ascii` on every Cigar) + brand-anchored token-overlap (name STARTS WITH the marca) → precise;
  vector fallback (sim≥0.58). Honest NO-MATCH when we lack the cigar (e.g. modern "New World"). Tested
  6/6 known cigars correct, false-positive "New World→Te-Amo" eliminated.
- **`forum_etl/vision_etl.py`**: VLM read batch → embed identities → RAG match → store
  `ai_summary` + `vlm_*` meta + `(:Post)-[:SMOKES {confidence,source}]->(:Cigar)`. Idempotent (`vlm_done`).
  Wired into `forum_etl/daemon.py`: vision pass every `CA_VISION_EVERY=4` cycles, batch `CA_VISION_BATCH=60`.
- **UI:** ✨AI summary section at the bottom of each post card (gold box). cigar tag links to matched product.
- **AI summary = GROUNDED CIGAR PROFILE** (fixed 2026-06-28 ~23:30): `vision_etl.cigar_profile()` builds
  the summary from the MATCHED CA record + exploded taxonomy — make/model, type (vitola/RG), blend
  (wrapper/binder/filler), origin, CA rating + year, price, and CA's tasting note. NO image description,
  NO fabrication. No-match → honest "not in our DB". The VLM is used only to IDENTIFY (band read); the
  background comes from our data. (Restart the forum daemon after editing vision_etl — it caches the import.)
- **Honest TODOs:** (1) RAG DB is ~7.9k *valid* cigars (graphsync near-caught-up),
  not 20k (that's terminal ids incl 404/blocked). (3) AWQ VLM would swap faster than fp16 (needs autoawq).
- **GPU:** the 2nd 4090 would let VLM live on card 2 + embedder on card 1 — no swaps, vision + embedding
  fully concurrent. On one card the swap (batched every 4th cycle) is the working compromise.

## Phase: P8 RICH PRODUCT-CONNECTED POSTS (2026-06-28 ~21:55) — live

Posts are now photo + comment + connected CA product facts (was: text + loose brand chip).

- **Images:** `parse_social.py` extracts `post_<id>_image<n>.jpg` from the Media section → `Post.image`/
  `images`. webapp serves them at `/media/*` (StaticFiles over `/home/deathstar/cigarscanner-social`).
  Feed cards are image-first (Instagram-style); media files skip-and-mark (no embed).
- **SMOKES edge (what's being smoked):** `store_qual.link_smokes()` name-matches each post's explicit
  `Cigar` field to a CA `(:Cigar)` (best by score) → persistent `(:Post)-[:SMOKES]->(:Cigar)`. Only links
  when we actually have the product. Post detail (`/api/post/{key}`) shows: the SMOKES cigar w/ facts +
  `related_products` (post embedding → nearest CA cigars, works for ANY post) + the brand's CA catalogue.
- **EMBEDDING STATUS:** ~**100%** of posts carry a 4096 vector (4431/4435; only image-only-no-text posts
  lack one). Every text/caption/cigar-tag post is embedded via the shared GPU service.
- **Empty captions fixed:** strip `## Share On…` headings + `_(no text)_`; image-only posts render the
  photo (no "(no text)" noise). likes parsed as a number.
- **Coverage note:** SMOKES is high for cigarscanner-social (explicit Cigar tag); cigargeeks forum posts
  (4143, no cigar field) connect via brand MENTIONS instead. As the 140k social `.md` files drain, SMOKES
  + photo coverage climb. Embedding 140k posts is the ongoing GPU cost (~5h at current rate) — 2nd 4090
  would let the embed service run dedicated on card 2 and clear it far faster.
- **NOTE:** cigargeeks forum crawler reached topic pages → real forum posts surged (4143). Social was
  re-cleared during this rebuild (re-ingestable from disk, no loss); rebuilding via the daemon.

## Phase: P7 REDDIT-STYLE FEED + MULTI-SOURCE LIVE INGEST (2026-06-28 ~19:10) — live

App reshaped to a product+culture feed; 3 qualitative sources ingest continuously.

- **App = vertical Reddit-style feed** (primary tab; Browse + Humidor kept). `webapp/static` rewritten:
  feed of post cards (source badge, author, location, time, caption, **product anchors**: gold cigar
  tag from `cigar_hint` + clickable Brand chips), infinite scroll, same dark/gold theme. Brand chip →
  filter feed; "view cigars" → Browse; cigar detail → "see what people say" → feed filtered.
- **Live updates:** `Post.ingested_at` (per-post, ON CREATE) drives recency. `/api/feed` (cursor) +
  `/api/feed/since` (new-count) → frontend polls every 15s → "▲ N new posts" pill → prepend. Verified
  posts 186→250 in 30s while watching.
- **Constant background loop:** `forum_etl/daemon.py` (poll 90s) via `run_forum_etl.sh` (now runs the
  daemon, not one-shot) + cron `@reboot`+`*/5` watchdog. Keeps the model continuously updated.
- **3 sources** (`forum_etl/etl.py` SOURCES): cigargeeks (smf), **cigarscanner-social**, **cubancigarwebsite**
  (added 2026-06-28; empty drop dir `/home/deathstar/cubancigarwebsite-mirror`, format-detect handler,
  TODO structured parser on first file).
- **cigarscanner-social format GROUNDED** (files landed): Instagram-style `post_<id>.md` (User/Posted/
  Location/**Cigar**/Likes + caption) + `*.jpg` media. `parse_social.py` parses the md (stores
  `cigar_hint`, `location`), **skips media** (skip-and-mark, no retry spam). `FORUM_BATCH=150`. ~6k files
  draining over time. Brand links fire when `cigar_hint`/caption hits the curated marca dict (classic
  brands); modern boutiques won't graph-link but `cigar_hint` is always stored for display.
- **NOTE:** forum posts' `ingested_at` was backfilled to a PAST base (15:00Z) so live social posts sort
  newest. New forum topic posts get real now() timestamps.

## Phase: P6 QUALITATIVE ETL + SHARED EMBED SERVICE (2026-06-28 ~18:40) — live

Forum + social qualitative text embedded into the SAME 4096 space as the cigars.

- **Shared GPU embed service** (`graphsync/embed_service.py`, `run_embed_service.sh`, :8078) = the
  SINGLE owner of Qwen-8B on the 4090. `embedder.py` now routes: `CA_EMBED_CLIENT=1` → `embed_remote`
  (service), else `embed_local`. graphsync daemon + forum ETL are CLIENTS → **one model resident
  (~15.5GB), never two** (the box-freeze guard). Restart order: stop daemon → start service → daemon
  as client. Cron `@reboot`+`*/10`. (Port 8077 was taken by another project → using 8078.)
- **Qualitative ETL** (`forum_etl/`): directory-listen cron over TWO drop dirs —
  `/home/deathstar/cigargeeks-mirror/pages` (kind=smf) + `/home/deathstar/cigarscanner-social`
  (kind=social). `etl.py` LangGraph: discover-new(mtime watermark `scratch/forum_processed.json`)
  → embed(service) → upsert. `run_forum_etl.sh` flock + cron `@reboot`+`*/5`. Log `scratch/forum_etl.log`.
- **Parsers:** `parse_smf.py` (grounded on real SMF markup: post_wrapper/poster/inner/keyinfo,
  board from breadcrumb). `parse_social.py` = format-DETECTING (json/jsonl/txt/html) — **cigarscanner-social
  was EMPTY at build time**, so its field-mapping is provisional; unknown formats are logged + left
  unmarked for a real parser pass (NOT silently dropped). **TODO: confirm social field map on first real file.**
- **Graph** (`store_qual.py`): unified `(:Post {key,source,author,posted_at,text,embedding<4096>})` +
  `(:Thread)` + `(:Post)-[:IN_THREAD]->(:Thread)` + `(:Post)-[:MENTIONS]->(:Brand)` (via curated marca
  dict `forum_etl/mentions.py`). Post vector index dim 4096 cosine. All MERGE = idempotent.
- **Validated:** 60 posts / 3 threads / 10 brand mentions from cigargeeks; **cross-modal search works**
  (cigar embedding → nearest forum Posts are on-topic); watermark idempotent.
- **⚠️ GPU tradeoff (NEW):** the embed service now serves BOTH cigar-sync AND forum/social ingestion,
  continuously. `auto_restore_vllm.sh` (fires when cigar crawl hits 100%) now tears down the embed
  service + daemon + forum ETL before starting vLLM — i.e. **restoring vLLM PAUSES all embedding incl.
  forum/social.** Since forum/social ingestion is ongoing, consider DISABLING auto_restore (remove its
  cron) and keeping the GPU on the embed service. Decision pending with user.

## Phase: P5 PERSONAL CIGAR APP (2026-06-28 ~17:00) — live on :8088

Local single-user replica of cigarbase.app over the FalkorDB graph; differentiator = OUR taxonomy.

- **`webapp/`** — FastAPI (`server.py`) + Cypher data layer (`queries.py`) + vanilla-JS SPA
  (`static/`). Launch `run_web.sh` (flock) on **:8088**; cron `@reboot` + `*/10` watchdog. Log
  `scratch/webapp.log`. Reuses cigar venv (added fastapi+uvicorn).
- **Endpoints:** `/api/facets` (brand[curated]/origin/wrapper_region/wrapper_type/filler_region +
  counts), `/api/cigars` (faceted filter + name search + sort + paging), `/api/cigar/{id}` (detail +
  exploded ingredient BOM + Qwen-4096 vector "similar cigars" off stored embeddings — no embedder
  needed), `/api/humidor` GET/POST/DELETE (personal `(:Owned)-[:OF]->(:Cigar)` nodes).
- **Brand dimension** (`graphsync/brands.py`): marca extraction from CA `name` (no brand field in
  source) via curated longest-match dict — **74% dict-matched**, rest honest first-token fallback
  (flagged `curated=false`, shown as "inferred" in UI, excluded from the Brand facet). `(:Brand)` +
  `MADE_BY` added in `normalize_cigar` (TAXO_VERSION=2). 298 Brand nodes.
- **Verified** (curl + Playwright screenshots scratch/shot_*.png): facets, faceted browse (Brazilian
  filler=388), detail w/ exploded chips + vector-similar, humidor CRUD, UI renders.
- **Honest gaps vs cigarbase:** NO AI band-image scanner (no vision model / band images), NO strength
  (not in CA data), NO venue directory / social. Free-text *semantic* search not wired (would need the
  8B embedder; GPU busy) — node-to-node "similar" covers the embedding showcase.

## Phase: P4 TAXONOMY / INGREDIENT EXPLOSION (2026-06-28 ~16:10) — live

Raw blend strings (wrapper/binder/filler/origin) exploded into a canonical ingredient graph.

- **`graphsync/taxonomy.py`** — canonical vocab + alias tables (GROUNDED in a complete distinct-value
  scan: 37 wrapper / 41 binder / 51 filler-atomic / 15 origin surface forms). `parse_component(raw)`
  → ({regions}, {leaftypes}, [unmapped]) via greedy longest-first span-claiming match; comma/slash/
  space-joined blends explode; abbreviations + typos + encoding corruption resolve. TAXO_VERSION=1.
- **Two axes split** (CA conflates them): `(:Region {name})` geo w/ `PART_OF` hierarchy
  (Connecticut/Pennsylvania→U.S.A.; Sumatra/Java→Indonesia; San Andrés→Mexico) +
  `(:LeafType {name,facet})` character (Shade-grown/Broadleaf/Habano/…).
- **Edges** (additive, raw `(:Leaf)`/`(:Origin)` kept for provenance): `ORIGIN_REGION`,
  `WRAPPER_REGION`+`WRAPPER_TYPE`, `BINDER_REGION`+`BINDER_TYPE`, `FILLER_REGION`(multi)+`FILLER_TYPE`.
  `falkor_store.normalize_cigar()` (idempotent MERGE) — also called inline from `upsert_cigar`.
- **Backfill:** `graphsync/normalize_backfill.py` — ran on 4,761 cigars in **8s, 0 unmapped**;
  25 Region + 4 LeafType nodes. Idempotent/resumable (skips nodes at TAXO_VERSION).
- **Ops:** `run_normalize.sh` (flock) + cron `@reboot` + `*/10` — explodes newly-graphed cigars,
  CPU/graph-only (no GPU, doesn't touch the embedder). Log `scratch/normalize.log`; unmapped (if any) →
  `scratch/taxonomy_unmapped.log`. **Re-normalize after editing taxonomy:** bump TAXO_VERSION, rerun backfill.
- **Granularity ceiling (honest):** explosion = (role × region [× wrapper leaftype]); CA has NO
  proportions / per-leaf priming / blend ordering — those stay empty until another source supplies them.
- **Verified:** explode a cigar → atomic ingredients; reverse index "cigars with Brazilian filler"=388
  (impossible pre-taxonomy); region hierarchy; filler-region aggregation (sums > cigar count = exploded).

## Phase: P3 GRAPHSYNC LIVE (2026-06-28 ~14:00) — Mongo → Qwen-4096 → FalkorDB

Incremental embedding + knowledge-graph sync running ALONGSIDE the crawl. Validated on real data.

- **Module:** `graphsync/` — `embedder.py` (Qwen3-Embedding-8B, **4096-dim**, SentenceTransformer
  normalize=True, hivemind pattern; weights at `/mnt/projects/cache/huggingface`), `falkor_store.py`
  (FalkorDB `cigar_knowledge` graph, idempotent MERGE + vector index), `sync_graph.py` (LangGraph:
  discover→embed_upsert loop), `daemon.py` (load-once, poll every 120s), `smoke_graph.py` (real-data smoke).
- **Store:** FalkorDB docker `cigar-falkor` on :6379 (volume `cigar_falkor_data`, restart unless-stopped).
  Graph `cigar_knowledge`. Vector index: `Cigar.embedding` dim=4096 cosine.
- **Schema:** `(:Cigar {ca_id,name,vitola,ring_gauge,price_usd,score,tasting_note,issue_date,url,
  document,embedding,graphed_at})` + `(:Origin)`/`(:Vitola)`/`(:Leaf)` via `FROM`/`SHAPE`/
  `HAS_WRAPPER|HAS_BINDER|HAS_FILLER`. (No Brand node — CA has no brand field; TODO extraction pass.)
- **Idempotency/watermark:** work item = `valid` Mongo doc with `_graphed_at` missing or `< _provenance.fetched_at`.
  After upsert, stamp `_graphed_at` on the Mongo doc ($set, non-destructive). Re-crawl bumps fetched_at → re-embed.
  MERGE on `ca_id`. Safe to kill/re-run; converges; runs safely during the crawl.
- **Ops:** `run_sync.sh` (flock single-instance) + cron `@reboot` + `*/10` watchdog. Log `scratch/graphsync.log`.
  **CHECK:** `tail scratch/graphsync.log`; `sudo docker exec cigar-falkor redis-cli GRAPH.QUERY cigar_knowledge "MATCH (c:Cigar) RETURN count(c)"`.
  Stop: add `run_sync` to the pkill line; remove cron line.
- **GPU MODE (2026-06-28 ~15:43):** vLLM Instruct **STOPPED** to free the 4090; embedder now runs on
  **CUDA fp16 (~16GB resident, 8GB free)** at **~453 docs/min** (~14× CPU). Backlog drained to 0;
  tracks the crawl in real time. Auto-device picked CUDA because the card is now free.
  - **vLLM is DOWN** (was `qwen3-30b` on :8000, other projects use it). **Restore:**
    `pkill -f graphsync.daemon` **first** (free the 16GB, else vLLM OOMs), then
    `cd /mnt/projects/dev/local-llm-server && setsid --fork ./serve.sh </dev/null >/dev/null 2>&1`.
    After vLLM is back, relaunch graphsync (`./run_sync.sh`) — auto-device will fall back to CPU (~32/min)
    since the card is full again. They cannot run on the 4090 simultaneously (16GB + 22GB > 24GB) — the
    2nd-4090 case: card 2 = embedder resident, card 1 = vLLM, both live at full speed.
  - Earlier CPU baseline (before freeing GPU): ~32 docs/min, lagged the crawl.
- **AUTO-RESTORE (armed):** `auto_restore_vllm.sh` (cron `*/10`) fires ONCE when the build is done —
  crawl `COMPLETE: True` (0 missing) AND graph pending=0 — then removes the graphsync cron, stops the
  embedder, frees VRAM, and relaunches vLLM via `serve.sh`. Guarded by sentinel `scratch/vllm_restored`
  + flock. Until then it's a cheap no-op. Log: `scratch/auto_restore.log`. Re-arm = delete the sentinel.
  Caveat: if the crawl never reaches 0 missing (permanently WAF-blocked ids), it won't fire — restore
  vLLM manually per the steps above. To restore vLLM BEFORE the build finishes, just run the manual steps.

## Phase: P2b RE-RUN (2026-06-28 ~11:25) — circuit-breaker engine

### Why the first P2 run FAILED (diagnosed 2026-06-28)
- First full run (pool=8, jitter 0.1–0.4s) died ~00:53 having collected **0 valid**:
  ids 257..11006 were **100% `status=403`**. The 151 valid docs in Mongo are ALL
  leftovers from P1 (ids 25000..25160), NOT from the crawl.
- Root cause = **rate/concurrency-induced sticky WAF block**, not a total ban. Live
  re-test: single serial requests get clean 200s; pool=2/3/4 over 24-id bursts = 0
  blocks; pool=8 trips it and it stays 403 for a (time-based) cooldown window.
- The old engine had **no feedback loop** — one `asyncio.gather`, blindly recorded
  403s, so once tripped it blasted ~26k worthless 403s and yielded nothing.
- Parser is FINE (false alarm earlier): re-parse of id 25000 = full record, classify
  `valid`. Model uses `name` (full cigar name), there is no separate `brand` field.

### The fix (this run)
- `browser_crawl.py` rewritten: worker-pool over an id queue + **WAF circuit breaker**
  (`TRIP_THRESHOLD=5` consec 403s → pause all workers, requeue tripping id, escalating
  cooldown `60s*2^trip`, recycle browser context for fresh fingerprint, resume; give up
  after `MAX_TRIPS=4` and end the run, leaving ids `blocked`=non-terminal for next run).
- `transports/browser.py`: added `recycle()` (rebuild context) + `_new_context()`.
- Default `CA_POOL=4` (graph.py). Validated: 150 fresh ids @ pool=4 → 150 valid, 0
  blocked, 0 trips, 2.32 ids/s.
- Run (resumable, just re-run on interruption — discover skips terminal):
  `CA_LO=1 CA_HI=27000 CA_POOL=4 PLAYWRIGHT_BROWSERS_PATH=~/.cache/ms-playwright \
    .venv/bin/python graph.py` → log `scratch/full_crawl2.log`.
- NOTE: crawl is network/WAF-bound, NOT GPU-bound — a 2nd 4090 buys 0% here.
- If the breaker keeps tripping at pool=4 (WAF hot for this session), drop to CA_POOL=2.

### Operations — survives SSH disconnect & reboot (2026-06-28)
- `run_crawl.sh` — flock-guarded, resumable, completeness short-circuit; CA_POOL=2 default.
- `monitor.py` / `run_monitor.sh` — detached status daemon (flock single-instance), every
  120s writes `scratch/status.txt` (latest snapshot) + `scratch/status_history.log` (trend);
  exits itself when catalog is 100% complete.
- crontab (deathstar): `@reboot` both + `*/30` crawl + `*/10` monitor (all flock-safe no-ops
  when already running). Cron daemon active.
- **CHECK STATUS:** `cat scratch/status.txt`  (or `tail scratch/status_history.log`).
- Stop everything: `crontab -l | grep -v cigar | crontab -` then
  `pkill -f cigar-aficionado-db; pkill -f ms-playwright/chromium_headless_shell`.

## Phase: P2 RUNNING (2026-06-28) — full catalog crawl [SUPERSEDED — see P2b]
- ID range **[1..27000]** (live ceiling = 26983, probed; sparse space, many gaps→404).
- **KEY FINDING:** plain HTTP (`requests`) is **fingerprint-blocked site-wide (403)** after any
  burst — sticky, not IP-based. A **real Chromium browser from the SAME IP gets 200**. So the
  T2 real-browser tier is the ONLY working transport; no proxy needed.
- Transport = `transports/browser.py` (Playwright Chromium, `--no-sandbox`, heavy sub-resources
  aborted, pool=8). Same engine OpenClaw wraps (OpenClaw's own CDP launcher choked on headless
  sandbox; engine underneath works). ~6.25 ids/s, 0 blocks at pool=8 → full run ~1.2h.
- `'blocked'` is a **NON-terminal** status (WAF block ≠ data); retried on re-run, counts as
  MISSING in reconcile. Never false-complete.
- Run: `CA_LO=1 CA_HI=27000 CA_POOL=8 PLAYWRIGHT_BROWSERS_PATH=~/.cache/ms-playwright \
    .venv/bin/python graph.py` → log `scratch/full_crawl.log`.
- **Resume after interruption: just re-run the same command** (discover skips terminal ids).
- New files: `schema.py`, `transports/http.py` (T1, blocked), `transports/browser.py` (T2),
  `crawler.py` (T1 engine), `browser_crawl.py` (T2 engine), `graph.py` (LangGraph spine).

## Phase: P0 COMPLETE (2026-06-28)

### Done
- Scaffold + `DESIGN.md` ledger written.
- venv: `.venv` (uv, py3.12) — requests, beautifulsoup4, lxml, pydantic, pymongo.
- `parsers/parser.py` — deterministic parser, grounded on real markup (ids 4097, 25000). Missing→None.
- `store/mongo.py` — idempotent upsert to `cigar_aficionado.ratings`, keyed `_id`=CA id.
- `smoke.py` — T1 HTTP→parse→validate→upsert→readback. **PASSED**:
  - 4097 → `quarantined` (no name; honest, no fabrication)
  - 25000 → `valid` (Arturo Fuente · 93 · Churchill · Dom. Rep. · $13.25 · 2024-02-01)
  - 26000 → `confirmed_404` (HTTP 404)
- OpenClaw installed on host (`openclaw` 2026.6.10, npm -g).
- Gateway running: `openclaw --profile cigardb gateway --port 18789 --auth token --token cigardb`
  on `127.0.0.1:18789`; `/health` = `{"ok":true,"status":"live"}`; **browser plugin loaded**.
  Log: `scratch/gateway.log`. Stop: `pkill -f "openclaw.*cigardb.*gateway"`.

### Grounded facts (see DESIGN.md for full)
- URL: `/ratings/{id}/name/--` — slug ignored; only numeric id matters.
- Valid id range ≈ [1 .. ~25xxx]; 26000+ → HTTP 404. (Exact max = P1 TODO.)
- Pages server-rendered; data in raw HTML → T1 HTTP suffices; OpenClaw browser = T2 anti-block escalation.

### NOT done (next, honestly)
- [ ] Point gateway provider at `:8000` vLLM (`qwen3-30b`). It currently boots with default
      `openai/gpt-5.5` — needs `openclaw config set` for the local OpenAI-compat provider.
- [ ] P1: harden parser on ~20 varied ids; binary-search exact max id (range 25000–26000).
- [ ] P1: build the LangGraph spine (seed→discover_ids→[fetch→parse→validate→upsert]→reconcile→report).
- [ ] P2: full crawl + reconcile completeness gate (the 100% contract).
- [ ] P3: wire OpenClaw browser skill as the T2 transport (fetch node escalation on block).

## Run the smoke again
`cd /mnt/projects/dev/cigar-aficionado-db && .venv/bin/python smoke.py`
