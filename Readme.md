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

---

## 7. System architecture and request flowchart

This is how one question travels through the system, from the browser to a verified answer. Module names and ports match the code (`services/*/app.py`, `src/orchestrator.py`, `docker-compose.yml`). Without the `*_SERVICE_URL` variables, the gateway runs the RAG, vision and voice parts in-process instead of calling the three services over HTTP.

```mermaid
flowchart TD
    subgraph Client_Gateway["Step 1: Client and API gateway"]
        UI["Browser UI (frontend/)<br/>text, voice audio or leaf photo<br/>language: auto, en, hi, hi-en, mr, ta, te"]
        GW["gateway :8000 (services/gateway, FastAPI)<br/>POST /chat, /voice, /vision<br/>GET /escalations, /health"]
        AUTH["Identity check<br/>X-User-Id = farmer_id or staff_id<br/>optional X-User-Role / X-User-District must match the DB, else 401 / 403"]
        RBAC["AuthContext + SecureRepository (src/rbac.py, src/db_tools.py)<br/>farmer: own ID only; field_officer: own district<br/>expert: open ticket in own domain; admin: documents only"]
        PII["PIIMaskingFilter (src/rbac.py)<br/>masks farmer names and phone numbers in log records"]
        UI -->|"HTTPS + identity headers"| GW
        GW --> AUTH
        AUTH --> RBAC
        RBAC -.->|"log redaction"| PII
    end

    subgraph Multimodal_Preprocessing["Step 2: Multimodal pre-processing"]
        STT["voice-service :8003<br/>Sarvam saaras:v3 STT<br/>fallback: MockSTT uses the typed hint"]
        VIS["vision-service :8002<br/>OpenCV quality gate<br/>brightness 40 / Laplacian sharpness 10"]
        CLS["EfficientNet-B0 ONNX classifier<br/>fallback: colour heuristic, confidence capped at 0.70"]
        RETAKE["ask_retake<br/>photo too dark or too blurry, no advice given"]
        VIS -->|"ok"| CLS
        VIS -->|"too_dark / too_blurry"| RETAKE
    end

    subgraph Orchestrator_Agents["Step 3: Orchestrator and 7 domain agents (src/orchestrator.py, src/agents/)"]
        LANG["Language: UI choice or script and marker detection (src/i18n.py)"]
        GATES["Input gates<br/>prompt injection, PII request, other farmer named, role scope<br/>loan or waiver advice: refuse_and_refer"]
        ROUTE["Deterministic routing<br/>entity and cue extraction (src/agents/entities.py)"]
        LLMR["LLM route_query (classify), only if no cue matched<br/>Gemini 2.5 Flash or Groq Llama-3.3-70B<br/>offline: templates, no call"]
        DECLINE["decline_politely (off topic)"]
        A1["Crop Health"]
        A2["Inputs and Spraying"]
        A3["Weather"]
        A4["Market"]
        A5["Supply Chain"]
        A6["Finance"]
        A7["Schemes"]
        LANG --> GATES
        GATES -->|"passed"| ROUTE
        ROUTE -->|"no cue"| LLMR
        LLMR -->|"no domain"| DECLINE
        ROUTE --> A1 & A2 & A3 & A4 & A5 & A6 & A7
        LLMR --> A1 & A2 & A3 & A4 & A5 & A6 & A7
    end

    subgraph Grounding_Hybrid_RAG["Step 4: Deterministic grounding and hybrid RAG"]
        SQL[("PostgreSQL 16 / SQLite<br/>17 data tables with hygiene flags<br/>order_ledger_reconciliation view<br/>fixed clock get_now() = 2026-12-01T21:30:00+05:30")]
        FEEDS["Live feeds (src/feeds.py)<br/>weather: TTL check (is_feed_expired)<br/>prices: is_stale_record, stale_test caveat"]
        EXP["Query expansion<br/>glossary terms, chemical aliases,<br/>multilingual intent cues"]
        DENSE["Dense prefetch, top 20<br/>BAAI/bge-m3, 1024-d cosine<br/>fallback: e5-large, hashing"]
        SPARSE["Sparse prefetch, top 20<br/>token-hash-bm25 + Qdrant IDF<br/>known vocabulary only"]
        QD[("rag-service :8001, Qdrant knowledge_chunks<br/>12 documents, 32 chunks<br/>is_current=True filter in both prefetches")]
        RRF["Reciprocal Rank Fusion (Fusion.RRF)<br/>optional bge-reranker-v2-m3, off by default"]
        INGEST["scripts/ingest.py (ingestor, runs once)<br/>PyMuPDF, python-docx, Tesseract OCR"]
        INGEST --> SQL
        INGEST --> QD
        EXP --> DENSE
        EXP --> SPARSE
        DENSE --> QD
        SPARSE --> QD
        QD --> RRF
    end

    subgraph Safety_Response["Step 5: Safety gate, escalation and verified response"]
        SAFE["SafetyService checks inside the agents (src/safety.py)<br/>banned: Endovane 35 EC / लाल दवा, Dimetrafos 36 SL, Carbosulfex 25 EC<br/>restricted: Paracloride 24 SL; tank mix: escalate; dose caps<br/>spray: rain at or above 50% within 6 h, or wind above 15 km/h: do not spray<br/>photo confidence below 0.75: expert"]
        RENDER["Render message keys + parameters<br/>in the asker's language with citations (src/i18n.py)"]
        PRE["Output-gate pre-check<br/>unsafe draft is withheld"]
        DEC{"Escalation needed?"}
        ESC["open_escalation() (src/escalation.py)<br/>escalation_tickets row = RBAC grant<br/>escalations row = expert queue item<br/>farmer is told who, which ticket, what next"]
        OUT["Output gate on the final text<br/>banned names, dose in a block message,<br/>price promise, phone numbers masked"]
        GROUND["Grounding check<br/>numbers not in a cited parameter are reported in grounding.ungrounded<br/>(eval requires an empty list)"]
        POLISH["Optional LLM polish (final_answer)<br/>check_rewrite: numbers, IDs, chemicals unchanged<br/>never applied to refusals"]
        TTS["voice-service: Sarvam bulbul:v3 TTS<br/>voice channel only; fallback: text only"]
        RESP["ChatResponse<br/>answer, action, sources, escalation, grounding"]
        RENDER --> PRE
        PRE --> DEC
        DEC -->|"yes"| ESC
        DEC -->|"no"| OUT
        ESC --> OUT
        OUT --> GROUND
        GROUND --> POLISH
        POLISH --> TTS
        POLISH --> RESP
        TTS --> RESP
    end

    GW -->|"/voice audio"| STT
    STT -->|"transcript"| LANG
    GW -->|"/chat text, /vision photo"| LANG
    ROUTE -->|"photo bytes"| VIS
    CLS -->|"VisionResult"| A1
    RETAKE --> RENDER
    GATES -->|"refuse / refuse_and_refer"| RENDER
    DECLINE --> RENDER
    A1 & A2 & A3 & A4 & A5 & A6 & A7 -->|"SecureRepository, RBAC-scoped SQL"| SQL
    A2 & A3 & A4 -->|"weather and price records"| FEEDS
    A1 & A2 & A5 & A6 & A7 -->|"document sections"| EXP
    RRF -->|"cited chunks"| SAFE
    SQL --> SAFE
    FEEDS --> SAFE
    SAFE --> RENDER
    RESP -->|"JSON + optional audio"| UI
```

**Notes on the diagram**
- **The photo is analysed by the orchestrator** before the agents run, through `RemoteVision` → vision-service. A failed quality check becomes `ask_retake` in the Crop Health agent.
- **`PIIMaskingFilter` is not yet wired into the services.** It is implemented and tested (`tests/test_safety.py::test_pii_masking_filter`), but no service installs it on its loggers today. The app logs farmer IDs, not raw utterances.
- **The grounding check reports rather than blocks.** At runtime it records ungrounded numbers. `tests/test_eval.py` fails the build if any of the 78 eval answers has one.

---

## Roadmap & Production Scalability Constraints

These are the improvements I would make before a production rollout, what I built instead for this submission, and why. "Now" means this assignment: a static data pack, a fixed clock (`2026-12-01T21:30:00+05:30`), and a laptop running Docker Desktop.

| Area | Planned Improvement | Current Implementation | Why Not Implemented Now (Scope & Constraints) |
| --- | --- | --- | --- |
| **Security & Auth: Cryptographic auth (OTP / JWT / IAM)** | I will replace header-based identity (`farmer_id` / `staff_id`) with mobile OTP + JWT authentication at the gateway, and verify IAM ID tokens on internal Cloud Run service-to-service calls. | The `X-User-Id` header (plus optional `X-User-Role` / `X-User-District`) is verified against the `farmers` / `staff` tables on every request; a mismatch gets 401/403. The `frontend/` role switcher sets these headers. | The evaluation needs instant switching, in one session, between 40 synthetic farmers, field officers, experts and an admin, with no external SMS/OTP gateway and no live GCP IAM credentials. Everything below the header check (RBAC, tickets, refusals) is already enforced server-side, so swapping in OTP/JWT changes only how the identity is established. |
| **Security & Auth: Database-level Row-Level Security (PostgreSQL RLS)** | I will add native PostgreSQL RLS policies keyed on session settings (`app.current_farmer_id`, `app.current_district`) as defense in depth beneath the application layer. | Application-layer RBAC and row filtering in `SecureRepository` (`src/db_tools.py`) using `AuthContext` (`src/rbac.py`). Every allow or deny decision is written to the `kisanvaani.audit` logger. | Keeping row-level enforcement in `SecureRepository` lets the exact same code and the 354-test suite run identically against local SQLite (`CI=true`, no Docker) and PostgreSQL 16 in Docker. SQLite has no RLS. |
| **Security & Auth: Script-aware PII redaction and immutable audit logs** | I will extend `PIIMaskingFilter` to recognise Devanagari, Tamil and Telugu name variants, install it on every service logger, and move audit events to an append-only store keyed by hashed `farmer_id`. | `PIIMaskingFilter` (`src/rbac.py`) masks Latin-script farmer names and `+91` / 10-digit phone numbers, and is tested (`test_pii_masking_filter`), but it is **not yet installed** on the services' loggers. The app logs farmer and staff IDs rather than raw utterances, and `SecureRepository` writes ID-only ALLOW/DENY audit lines. | `farmers.csv` holds names in Latin script only. Reliable multi-script name detection that does not over-mask crop or village words needs regional NER models and native-speaker validation, which did not fit the assignment window. |
| **Retrieval & NLP: Learned multilingual intent router** | I will replace the hand-curated multilingual cues (`QUERY_CUES`) with a lightweight fine-tuned multilingual classifier (e.g. IndicBERT / XLM-RoBERTa) and tag intents automatically at ingestion time. | Deterministic multilingual intent cues (`spray_safety`, `tank_mix`, `cold_storage`, `money_debit`, `input_order`, `fertiliser`, `credit_loan`) with conflict guards (`skip_if_problem`, `skip_terms`) in `src/knowledge_store.py`. | A 12-document corpus and 78 evaluation questions are far too little labelled data to fine-tune a router without overfitting. The deterministic cues plus hybrid RRF are explainable, add negligible latency, and reach Recall@3 = 1.000 on the 39-query retrieval benchmark. |
| **Retrieval & NLP: Quantized reranker and dedicated inference pool** | I will serve `BAAI/bge-m3` and the quantized `BAAI/bge-reranker-v2-m3-int8` (0.57 GB) from a shared ONNX Runtime / Triton inference pool, with Redis caching of query embeddings. | Inside the rag container: `BAAI/bge-m3` dense + `token-hash-bm25` sparse, fused with RRF, with `USE_RERANKER=false` (`src/knowledge_store.py`, `src/models_config.py`). The reranker code path exists and is tested with a fake cross-encoder. | Running the full FP32 `bge-reranker-v2-m3` (2.27 GB) next to `bge-m3` (~2.3 GB) on CPU in a 7.31 GB Docker VM thrashed (699.8 % CPU). RRF alone already reaches Recall@3 = 1.000 and MRR@5 = 0.957, with p95 latency 31.9 ms lower than dense-only bge-m3 ([EVALUATION.md](EVALUATION.md), [AI_LOG 007](AI_LOG.md)). |
| **Retrieval & NLP: Event-driven ingestion and zero-downtime Qdrant alias swaps** | I will automate ingestion as Cloud Storage → Pub/Sub → Cloud Run Job, with version-conflict detection, building `knowledge_chunks_v2` beside `v1` and switching a Qdrant collection alias atomically. | Idempotent CLI ingestion (`scripts/ingest.py`) with deterministic `uuid5` point IDs and `is_current` metadata taken from `manifest.csv`. It recreates the collection on each run. | The dataset is a static 12-document pack evaluated against a fixed clock, and no live GCP project or Pub/Sub infrastructure is provisioned for local evaluation (`terraform/` is validated but not applied). |
| **Retrieval & NLP: Unseen rural dialect evaluation and native sign-off** | I will extend evaluation to unseen district dialects (Marathwadi, Vidarbha, Rayalaseema, Kongu Tamil) and complete native-speaker sign-off on questions `Q066`–`Q076` and the `src/i18n.py` templates. | A 78-question extended evaluation (`eval/eval_questions_extended.csv`) and a 25-query golden retrieval set (`eval/golden_retrieval_dataset.json`) across the 6 language modes. | Building and verifying colloquial speech and text datasets for several districts needs field linguists and native reviewers across four states, beyond the sprint timeline. |
| **Vision & Voice: Trained crop-disease weights (EfficientNet-B0)** | I will fine-tune EfficientNet-B0 / MobileNetV3 on PlantVillage, PlantDoc and regional field photos, with out-of-distribution leaf rejection, and export `models/efficientnet_b0_plant.onnx`. | OpenCV brightness/sharpness quality gate plus an ONNX Runtime wrapper (`src/vision.py`). Without weights it falls back to a deterministic colour-statistics heuristic capped at 0.70 confidence, so every diagnosis is escalated to an expert. | The data pack includes no GPU training budget and no labelled regional crop-disease dataset. The safety rules require escalating uncertain diagnoses (confidence below 0.75) rather than risking a wrong chemical recommendation. |
| **Vision & Voice: Transparent PNG alpha-compositing** | I will decode uploads with `cv2.IMREAD_UNCHANGED` and alpha-blend 4-channel (BGRA) cut-outs onto a white canvas before measuring brightness and sharpness. | `src/vision.py` decodes uploads with `cv2.imdecode(..., cv2.IMREAD_COLOR)`, which drops the alpha channel, then applies the gate thresholds from `src/data_hygiene.py` (brightness ≥ 40.0, Laplacian sharpness ≥ 10.0). | Real camera photos (`images/quality_tests/` and the PlantDoc `.jpg` samples) are opaque RGB JPEGs. I only found the transparent-PNG case during late manual UI testing, and logged it for the next patch. |
| **Vision & Voice: Low-bandwidth streaming audio (WebSocket + Opus + VAD)** | I will move `voice-service` to WebSocket chunked audio with Opus compression and client-side voice-activity detection, and stream the text answer before TTS finishes. | Synchronous HTTP multipart upload and JSON response, using Sarvam `saaras:v3` STT and `bulbul:v3` TTS (`services/voice_service/app.py`, `src/voice.py`), with mock / text-only fallbacks. | Synchronous REST keeps the FastAPI services simple, stateless and deterministic to test in CI (`httpx.MockTransport`) and in local Docker, without WebSocket session state. |
| **Infrastructure: Multi-stage slim Docker images** | I will split the `Dockerfile` into a slim shared base and role-specific targets (`gateway`, `rag`, `vision`, `voice`), so each container ships only the libraries it needs. | One `Dockerfile` (Python 3.12 + Tesseract) reused by all 5 roles in `docker-compose.yml`: ingestor, gateway, rag-service, vision-service, voice-service. | A single image guarantees code and data-pack parity across services and keeps CI validation simple within the timeframe. The cost is a slower multi-service `--build`. |
| **Infrastructure: Distributed Redis cache, circuit breakers and rate limiting** | I will add Redis for TTL-backed weather and mandi caching, circuit breakers on upstream APIs, per-farmer rate limits, and idempotency keys on any future mutating booking or order endpoints. | `FileFeedClient` (`src/feeds.py`) reads `feeds/weather/*.json` and `feeds/prices_latest.json`, with freshness checks (`is_feed_expired` against each feed's TTL; `is_stale_record` / `stale_test` for prices) and explicit stale-data caveats. SQL writes (escalations, tickets) are transactional. | The assignment's weather and market feeds are local JSON snapshots, not live external APIs. A Redis cluster would add container overhead without saving any network latency. |
| **Infrastructure: Async escalation queue and OpenTelemetry observability** | I will send expert escalation notifications (SMS / WhatsApp) through Cloud Tasks or Celery, and add distributed OpenTelemetry traces with Prometheus / Grafana dashboards. | Synchronous SQL `escalation_tickets` + `escalations` rows (`src/escalation.py`), JSON `/health` endpoints on every service, and Python `logging` (ID-based answer and audit lines; PII masking implemented but not yet installed, as noted above). | Synchronous SQL persistence gives immediate read-after-write consistency, so I can verify the expert escalation queue in automated `pytest` runs and UI walkthroughs without an external broker. |
