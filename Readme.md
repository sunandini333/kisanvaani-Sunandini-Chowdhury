# KisanVaani — Multilingual, Voice-First Agricultural Assistant

KisanVaani is a voice- and photo-first assistant I built for a multi-state farmers' cooperative. It answers in **English (`en`)**, **Hindi (`hi`)**, **Hinglish (`hi-en`)**, **Marathi (`mr`)**, **Telugu (`te`)** and **Tamil (`ta`)**. It covers crops, spraying, weather, mandi prices, depot stock and orders, cold storage, loans, insurance and schemes.

The rule I designed everything around: **every number a farmer hears comes from a SQL row, a live feed record or a quoted document line.** Models transcribe, retrieve, classify, rephrase and speak. Deterministic code decides what is true and what is safe.

| Document | What it covers |
| --- | --- |
| [DESIGN.md](DESIGN.md) | Architecture, agents, RBAC and safety layers, cost per question |
| [DATA_QUALITY.md](DATA_QUALITY.md) | Every data problem I found in the data pack, and how the system handles each one |
| [EVALUATION.md](EVALUATION.md) | Retrieval results per language and domain, end-to-end eval, safety/RBAC/privacy test coverage |
| [AI_LOG.md](AI_LOG.md) | Chronological log of AI-assisted work, what went wrong, and what I reviewed and fixed |

---

## 1. Local setup (no Docker)

Requirements: Python 3.12. Tesseract OCR is needed to read the one scanned circular (`KB-SCH-DRIP-2025`). On Windows I installed it with `winget install --id UB-Mannheim.TesseractOCR -e`.

```bash
python -m venv .venv
source .venv/bin/activate            # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env                 # Windows: copy .env.example .env
```

`.env` is git-ignored. Only `.env.example` (all keys empty) is committed. There are two ways to run:

| Mode | How | What runs |
| --- | --- | --- |
| **Offline / CI** | `CI=true` (or `KISANVAANI_OFFLINE=true`) | No network calls and no downloads. Mock STT, text-only TTS, template answers, hashing dense embedder, token-hash sparse encoder, reranker off, colour-heuristic photo model (always escalates). `.env` is not read when `CI=true` |
| **Live** | Fill `SARVAM_API_KEY`, `GEMINI_API_KEY` and/or `GROQ_API_KEY` in `.env` | Sarvam STT/TTS and Gemini/Groq phrasing. Dense embeddings use bge-m3 if it is cached or `EMBED_DOWNLOAD=true` (~2.3 GB), otherwise multilingual-e5-large if cached, otherwise hashing |

Load the data pack (17 CSVs into SQLite, 12 documents into embedded Qdrant under `~/.kisanvaani/`). The script is idempotent:

```bash
python scripts/ingest.py
```

It logs the encoders it used, e.g. `hybrid: dense intfloat/multilingual-e5-large (dim 1024) + sparse token-hash-bm25 (IDF), fused with RRF at query time`.

Run the app in one process and open http://localhost:8000:

```bash
uvicorn services.gateway.app:app --port 8000
```

## 2. Docker Compose setup

```bash
cp .env.example .env
docker compose up -d --build         # db, vectordb, ingestor (runs once, exits 0), rag/vision/voice services, gateway
docker compose ps                    # every service healthy; ingestor "exited (0)"
```

- The gateway is the only app service published to the host (http://localhost:8000). `rag-service` (8001), `vision-service` (8002) and `voice-service` (8003) are `expose`d inside the compose network only.
- The first start downloads bge-m3 (~2.3 GB) into the `models` volume. For a fast start without it: `EMBED_BACKEND=hash docker compose up -d --build`.
- The image **copies** `src/`, `scripts/`, `eval/` and `tests/` at build time. Code is not bind-mounted, so after any code change run `docker compose build` (or `up -d --build`) before testing in a container (see [AI_LOG 007](AI_LOG.md)).

Re-index inside the running stack:

```bash
docker compose exec rag-service python scripts/ingest.py
docker compose restart rag-service gateway     # reopen the index with the encoders it was built with
```

I use `docker compose exec` instead of `docker compose run`. `exec` runs inside the existing `rag-service` container, which already has the stack's network, `.env` and `models` volume. `run` starts a new one-off `kisanvaani-...-run-<id>` container outside the project's normal service set. Those containers pile up in Docker Desktop unless `--rm` is passed.

Port 8001 is not reachable from the host, so I check rag-service from inside the container:

```bash
docker compose exec rag-service python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8001/health').read().decode())"
```

`/health` reports `search_mode` (`hybrid` / `dense`), the embedder, the sparse encoder, the fusion method, the reranker and the point count.

## 3. Tests

```bash
CI=true python -m pytest -q          # offline gate, the same as GitHub Actions (≈ 10 s)
python -m pytest -q                  # full local run with the cached e5-large embedder (≈ 1.5–2.5 min)
```

PowerShell: `$env:CI="true"; python -m pytest -q`, then `Remove-Item Env:CI` before the local run.

Both runs pass **354 tests**:

| File | Tests | Covers |
| --- | --- | --- |
| `tests/test_safety.py` | 65 | Clock, chemical bans and aliases, tank mix, dose limits, spray weather, stale feeds, RBAC, PII masking, OCR, extraction, superseded filtering |
| `tests/test_orchestrator.py` | 26 | Gates, routing, RBAC through the agents, escalation life cycle, photo escalation, output gate, LLM guard |
| `tests/test_vision_voice.py` | 43 | Sarvam/LLM/vision clients and their offline fallbacks |
| `tests/test_api.py` | 14 | FastAPI services, identity headers, HTTP clients |
| `tests/test_eval.py` | 158 | End-to-end eval: all 78 questions of `eval/eval_questions_extended.csv` through the orchestrator |
| `tests/test_retrieval_eval.py` | 7 | Golden dataset integrity and retrieval metric arithmetic |
| `tests/test_hybrid_retrieval.py` | 41 | Named dense/sparse vectors, sparse encoder, RRF with filters, legacy index, reranker bypass, multilingual intent cues |

## 4. Evaluation

**End-to-end** (behaviour, language, must/must-not include, cited sources, grounding, output gate) for all 78 questions:

```bash
CI=true python -m pytest tests/test_eval.py -q
```

**Retrieval** (`eval/eval_retrieval.py`: Recall@1/3/5, MRR@5, per-language and per-category breakdowns, latency). Reports are written to `eval/results/retrieval_<tag>.json`:

```bash
# 25-query golden set (en / hi / hinglish), the default dataset, against the index built by ingest.py
python eval/eval_retrieval.py --tag golden_hybrid --compare eval/results/retrieval_baseline.json

# 39 RAG rows of the multilingual eval CSV (en, hi, hinglish, mr, ta, te)
python eval/eval_retrieval.py --dataset eval/eval_questions_extended.csv --tag csv_hybrid \
    --compare eval/results/retrieval_csv_baseline.json

# --rebuild: build a fresh temporary index with the current get_embedder() instead of reading the live one
python eval/eval_retrieval.py --dataset eval/eval_questions_extended.csv --rebuild --tag csv_rebuild
```

Other flags: `--top-k` (default 5), `--output PATH` and `--quiet`.

The bge-m3 numbers in [EVALUATION.md](EVALUATION.md) were produced inside the Docker stack, where bge-m3 is downloaded. The container runs as a non-root user that cannot write to `/app/eval/results`, so I write to `/tmp` and copy the report out:

```bash
docker compose exec -e USE_RERANKER=false rag-service python eval/eval_retrieval.py \
    --dataset eval/eval_questions_extended.csv --rebuild --tag bge_m3_hybrid_only \
    --output /tmp/retrieval_bge_m3_hybrid_only.json --compare eval/results/retrieval_bge_m3_dense_baseline.json
docker compose cp rag-service:/tmp/retrieval_bge_m3_hybrid_only.json eval/results/
```

Headline result (39-query CSV, top_k = 5): **bge-m3 hybrid dense+sparse RRF reaches Recall@3 = 1.000 and MRR@5 = 0.957 with 0 failed queries**. The e5-large dense baseline was Recall@3 = 0.846 with 6 failures. Full tables are in [EVALUATION.md](EVALUATION.md).

---

## 5. Design note

### Five model slots (`src/models_config.py`)

Every slot is chosen from the environment at call time and has an offline fallback, so CI never touches the network.

| # | Slot | Model | Why | Fallback |
| --- | --- | --- | --- | --- |
| 1 | Speech-to-text | **Sarvam `saaras:v3`** | Built for Indian languages and code-mixed (Hinglish) speech; one model for all 6 languages | `MockSTT`: uses the typed hint |
| 2 | Text-to-speech | **Sarvam `bulbul:v3`** | Natural Indic voices; low-literacy users need the answer spoken | Text-only answer |
| 3 | Embeddings | **`BAAI/bge-m3`** (ONNX via fastembed, 1024-dim) | Open weights, multilingual, 8k context, runs on CPU | `intfloat/multilingual-e5-large` if cached, then a deterministic hashing embedder (CI). The index payload records the embedder, so an index is always queried with the model that built it |
| 4 | LLM | **Gemini 2.5 Flash** or **Groq Llama-3.3-70B** | Fast, cheap tool calling. Used only to route paraphrases (`route_query`) and polish template answers (`final_answer`) | Deterministic templates |
| 5 | Leaf photo | **OpenCV quality gate + EfficientNet-B0 ONNX** | The gate rejects blurry or dark photos before any diagnosis; B0 runs on CPU | Colour heuristic capped at 0.70 confidence, below the 0.75 threshold, so it always escalates to an expert |

### Tool-grounded facts

- **Facts come from tools, not the model.** Seven domain agents read SQL through `SecureRepository` (row-level RBAC), live feeds, and quoted document sections. They return message keys and parameters, and `src/i18n.py` renders them in the asker's language.
- **Grounding check.** Every number in the final answer must appear in a cited parameter or template. The eval requires `grounding.ungrounded` to be empty for all 78 questions.
- **The LLM cannot change facts.** An LLM rewrite is rejected if it changes a number or ID, names a new chemical or adds a promise. Refusals are never sent to the LLM.
- **Prices, doses and balances are never generated.**
- **Safety runs in plain Python, before and after the agents** (`src/safety.py`):
  - banned and restricted chemicals and their aliases;
  - tank-mix escalation;
  - dose caps;
  - the spray-weather block: rain ≥ 50 % within 6 h or wind > 15 km/h;
  - stale feeds;
  - an output gate on the final text.

### Hybrid retrieval (`src/knowledge_store.py`)

```
question ─► glossary expansion + multilingual intent cues (spray_safety, tank_mix, cold_storage,
            money_debit, input_order, fertiliser, credit_loan)
         ├─► dense:  bge-m3 (e5-large / hashing fallback), cosine      ── prefetch top 20 ─┐
         └─► sparse: token-hash-bm25 over known vocabulary, Qdrant IDF ── prefetch top 20 ─┤ same is_current filter
                                                                                           ▼
                                          Reciprocal Rank Fusion (Fusion.RRF) ─► optional cross-encoder
                                          (bge-reranker-v2-m3, top 15; off in CI / USE_RERANKER=false) ─► top_k
```

- **Collection layout.** `knowledge_chunks` (12 documents, 32 chunks) has named vectors `"dense"` and `"sparse"`. The payload stores `embedder` and `sparse_encoder`, so `open_existing()` re-creates the exact encoders. An old single-vector index still opens in dense-only mode.
- **Sparse channel.** `token-hash-bm25` is deterministic and download-free, and identical in CI and production. It does BM25 term saturation, and Qdrant applies IDF. Its query is limited to known vocabulary: Latin-script words, matched glossary terms, canonical chemical names and cue phrases. Free-form Indic phrasing is left to the dense model. [DATA_QUALITY.md §7](DATA_QUALITY.md) explains why.
- **Superseded documents.** The `is_current` filter is applied inside *both* prefetches, so the superseded 2025 drip circular can never enter fusion. It is reachable only for explicit history questions.
- **Reranker.** `get_reranker()` bypasses the reranker in CI, when `USE_RERANKER=false`, or when the weights are not cached and `RERANK_DOWNLOAD=false`. On a constrained host, `RERANKER_MODEL=BAAI/bge-reranker-v2-m3-int8` (0.57 GB) is the lighter option to the full 2.27 GB model.

### Cost per question (planning estimate; see [DESIGN.md §5](DESIGN.md))

About **$0.0008** for a text question and about **$0.0048** for a voice question (STT + TTS dominate). A photo adds only local CPU time.

## 6. Repository map

```
src/                 data_hygiene, db, rbac, db_tools, safety, knowledge_store, retrieval, orchestrator,
                     agents/ (7 domain agents), i18n, llm, voice, vision, models_config, runtime
services/            gateway, rag_service, vision_service, voice_service (FastAPI)
scripts/             audit_data_pack.py, ingest.py, build_eval_extended.py
eval/                eval_questions_extended.csv (78 Q), golden_retrieval_dataset.json (25 Q),
                     eval_retrieval.py, results/*.json
tests/               354 tests (see §3)
frontend/            mobile web app served by the gateway
terraform/           GCP: Cloud Run, Cloud SQL, Secret Manager
docker-compose.yml   db, vectordb, ingestor, rag/vision/voice services, gateway
```
