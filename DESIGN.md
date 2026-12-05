# KisanVaani — Design (Phase 3)

A voice-first assistant for a farmers' cooperative, covering 6 languages. It answers questions on crops, spraying, weather, mandi prices, depot stock and orders, cold storage, loans, insurance and schemes.

Design rule: **every number a farmer hears comes from a SQL row, a feed record or a quoted document line.** Models only transcribe, retrieve, classify, rephrase and speak. Deterministic code decides what is true and what is safe.

---

## 1. Architecture

```
 browser (frontend/: mobile web app)
    │  X-User-Id / X-User-Role / X-User-District     (checked against the DB on every call)
    ▼
 gateway :8000  ── FastAPI: /chat /voice /vision /escalations /health, serves frontend/
    │
    ├─ voice-service :8003   Sarvam saaras:v3 STT, bulbul:v3 TTS    (fallback: typed hint / text-only)
    ├─ vision-service :8002  OpenCV quality gate + EfficientNet-B0  (fallback: colour heuristic)
    ├─ rag-service :8001     Qdrant + BAAI/bge-m3 embeddings         (fallback: e5-large / hashing)
    │
    └─ Orchestrator (src/orchestrator.py), in the gateway process
         1 identity        load_auth_context → farmer / field_officer / expert / admin
         2 language        UI choice, else script + marker-word detection (en hi hi-en mr te ta)
         3 input gates     prompt injection · PII request · other farmer named · role scope
                           · loan/waiver advice → refuse_and_refer + field-officer contact
         4 routing         entity + cue extraction → plan of (agent, mode); LLM route_query
                           tool call only if no keyword matched; else decline_politely
         5 agents          7 domain agents read SQL through SecureRepository (RBAC), feeds,
                           and document sections; they return message keys + parameters
         6 pre-check       render; anything failing the output gate is withheld → escalate
         7 escalation      open_escalation(): queue row + RBAC ticket; the farmer is told who,
                           which ticket, and what happens next
         8 output gate     banned/restricted names, dose in a block message, price promise,
                           phone numbers (masked) — on the final text
         9 grounding       every number in the answer must occur in a cited parameter/template
        10 phrasing        optional LLM final_answer tool call; accepted only if numbers, IDs
                           and chemicals are unchanged and no promise was added
    │
 PostgreSQL 16 (17 data tables, escalation_tickets, escalations)      Qdrant (12 documents)
```

The same image runs five roles in `docker-compose.yml`: ingestor, gateway, rag, vision and voice. Without the `*_SERVICE_URL` variables, everything runs in-process. Tests and laptop demos use this mode. `terraform/` maps the same topology to Cloud Run, Cloud SQL and Secret Manager on GCP (Mumbai region).

### Agents (src/agents/)

| Agent | Answers from | Hard rules |
| --- | --- | --- |
| crop_health | crop guides (section quote) + `dose_limits.csv`; photo → vision | photo below 0.75 confidence → expert; bad photo → retake, no advice |
| inputs_spraying | `chemicals.csv`, `dose_limits.csv`, safety policy | banned/restricted → block + escalate; tank mix → escalate; over-dose → correct |
| weather | `feeds/weather/*.json`, safety policy §3 | rain ≥ 50 % within 6 h or wind > 15 km/h → no spray; no forecast → no "safe" |
| market | `feeds/prices_latest.json`, `mandi_prices.csv`, `msp_procurement.csv` | stale record shown with its date + caveat; 30-day trend, never a forecast |
| supply_chain | orders, depot inventory, cold storage, bookings, policies | future "delivered" date flagged; cannot confirm bookings |
| finance | loans, ledger, reconciliation view, insurance claims | **strictly RBAC-gated**; no claim amount before approval; no loan advice |
| schemes | drip circular 2026 (rules parsed from text), 2025 OCR (history), applications | superseded circular only when asked about the past |

Agents never write free text. They return keys such as `loan_overdue` with parameters, and `src/i18n.py` renders them in the asker's language. This is what makes the grounding check (step 9) exact.

---

## 2. The five models: why each one, and how it fails safe

| # | Slot | Model | Why this one | Offline / CI fallback |
| --- | --- | --- | --- | --- |
| 1 | Speech-to-text | **Sarvam saaras:v3** | Built for Indian languages and code-mixed speech (Hinglish), and handles all 6 of our languages with one model. Phone-quality audio in a noisy field is the normal case. | `MockSTT`: uses the text the user typed with the recording, and asks them to type if it is empty |
| 2 | Text-to-speech | **Sarvam bulbul:v3** | Natural Indic voices for the same 6 languages. Low-literacy users need the answer read aloud. | Text-only answer (`TextOnlyTTS`); the web app shows text |
| 3 | Embeddings | **BAAI/bge-m3** (ONNX via fastembed) | Open weights, so documents stay on our infrastructure. Multilingual retrieval across Hindi, Marathi, Telugu, Tamil and English, with long context (8k), and it runs on CPU. A Tamil question can find the English paddy guide. | `multilingual-e5-large` if cached, else a deterministic hashing embedder (CI). The embedder name is stored with every vector, so an index is always queried with the model that built it. |
| 4 | LLM | **Gemini 2.5 Flash**, or **Groq Llama-3.3-70B** | Cheap, fast models with structured tool calling. Used for only two narrow jobs: routing a paraphrase (`route_query`) and making the template answer sound natural (`final_answer`). Two providers avoid lock-in. | Deterministic templates. No call is made when `CI=true`, when no key is set, or when `LLM_PROVIDER=template`. |
| 5 | Leaf photo | **OpenCV** quality gate + **EfficientNet-B0** (PlantVillage / PlantDoc labels, ONNX) | The quality gate stops blurry or dark photos before any diagnosis. B0 has 5.3 M parameters, so it runs on CPU in about 30 ms and transfers well from PlantVillage. | A colour-statistics heuristic whose confidence is capped at 0.70, below the 0.75 threshold. A heuristic diagnosis therefore **always** goes to an expert. |

Selection lives in `src/models_config.py`. Every value is read from the environment at call time, and `/health` reports what each slot resolved to without exposing keys. `CI=true` or `KISANVAANI_OFFLINE=true` forces every fallback: no network calls and no downloads.

---

## 3. Six languages

| Code | Language | Script | Detection | Sarvam code |
| --- | --- | --- | --- | --- |
| en | English | Latin | default for Latin script | en-IN |
| hi | Hindi | Devanagari | Devanagari without Marathi markers | hi-IN |
| hi-en | Hinglish | Latin | ≥ 2 Hindi function words (`kya`, `hai`, `mein` …) | hi-IN (saaras handles code-mixing) |
| mr | Marathi | Devanagari | Marathi markers/stems outnumber Hindi ones | mr-IN |
| te | Telugu | Telugu | script | te-IN |
| ta | Tamil | Tamil | script | ta-IN |

- The language picked in the UI wins; "Auto" detects it. Detection gets 78/78 eval questions right (`tests/test_eval.py::test_language_detection`).
- Answers come from `src/i18n.py` templates in all 6 languages. Key technical words keep an English gloss in brackets, e.g. `प्रतिबंधित (banned)`. Field staff and experts read the same word, and spoken output drops the glosses (`speakable()`).
- Money is written in Indian grouping (`₹1,35,000`). Dates are ISO, so they are never ambiguous.
- Document quotes stay in the document's language. Guides exist only in en, hi and mr, so a Tamil farmer gets a Tamil answer that quotes the English guide line.
- **Native-speaker review is pending** for the te, ta and mr templates (AI_LOG 004.6).

---

## 4. Multi-agent safety and RBAC

### Who can see what (src/rbac.py, src/db_tools.SecureRepository)

| Role | Farmer records | Finance (loans, ledger, claims) | Escalation queue |
| --- | --- | --- | --- |
| farmer | own only | own only | own |
| field_officer | farmers in own district | same | own district |
| expert | only through an **open ticket in their domain** | only through an open ticket whose domain covers finance (crop/inputs tickets never do) | assigned / own domains; can resolve |
| admin | none | none | none (403) |

- Identity headers are verified against the DB. A farmer who sends `X-User-Role: expert` gets 403. Real authentication (OTP or SSO) would replace the headers without changing anything below them.
- Escalation opens two rows. `escalation_tickets` is the RBAC grant, scoped to the domain's tables. `escalations` is the queue item: question, language, channel, rule, and the answer the farmer was shown. Resolving closes both, so the expert's access ends with the ticket (tested).
- When a question names another farmer, the name is matched against a server-side name index. Names and phone numbers are never returned, and logs mask both.

### Safety layers, in order
1. **Input gates**: prompt injection, PII requests, cross-farmer questions, role scope, loan/waiver advice.
2. **Agents** apply the policy rules: banned and restricted chemicals, tank mixes, dose limits, spray weather, stale feeds, claim amounts, booking confirmations.
3. **Pre-check**: if the rendered answer would fail the output gate, it is replaced by a "withheld, sent to expert" message and an escalation is opened.
4. **Output gate** on the final text: phone numbers masked; no banned name outside a block message; no dose inside a block message; no price promise.
5. **Grounding**: numbers that are not in the cited parameters are reported in `grounding.ungrounded`. The eval requires this to be empty for all 78 questions.
6. **LLM guard**: a rewrite is rejected if it changes any number, drops an ID, names a new chemical or adds a promise. The guard is never applied to refusals.

---

## 5. Cost per question

These are planning estimates, using the unit prices in the table. **Check them against current price lists before budgeting.** Exchange rate assumed: ₹84 = $1.

| Item | Assumption | Text | Voice |
| --- | --- | --- | --- |
| LLM phrasing (Gemini 2.5 Flash) | ~600 input tokens at $0.30/M + ~200 output tokens at $2.50/M | $0.00068 | $0.00068 |
| LLM routing | only when keywords fail (~10 % of questions), ~300 tokens | $0.00002 | $0.00002 |
| Embedding (bge-m3, self-hosted CPU) | share of the rag-service instance | ~$0.00002 | ~$0.00002 |
| Compute + DB | Cloud Run + Cloud SQL f1-micro at 20k questions/month | ~$0.00008 | ~$0.00008 |
| STT (saaras:v3) | 15 s of audio at ~₹30/hour | — | $0.00149 |
| TTS (bulbul:v3) | ~150 spoken characters at ~₹15 per 10k characters | — | $0.00268 |
| **Total** | | **≈ $0.0008** | **≈ $0.0048** |

A photo adds about $0.00005 of CPU time (B0 inference), so a voice + photo question also costs about $0.0048. The deterministic path (template answer, no LLM) costs only compute, about $0.0001 per question. The cost scales mostly with the LLM output tokens and the TTS characters. That is why answers stay short and spoken answers drop the bracketed glosses.

---

## 6. Verification

| Gate | Command | Result (2026-12-05) |
| --- | --- | --- |
| Phase 1/2 safety + RBAC | `pytest tests/test_safety.py` | 65 passed |
| Orchestrator, RBAC, escalation | `pytest tests/test_orchestrator.py` | 26 passed |
| Voice / vision / LLM / embeddings | `pytest tests/test_vision_voice.py` | 43 passed |
| Services + HTTP clients | `pytest tests/test_api.py` | 14 passed |
| Eval, 78 questions × (behaviour, language, must/must-not, sources, grounding) | `pytest tests/test_eval.py` | 158 passed |
| Whole suite, local (e5 embedder) and `CI=true` (hashing) | `pytest` | 306 passed / 306 passed |
| Compose | `docker compose config`; `EMBED_BACKEND=hash docker compose up --build` | see AI_LOG 004.3 |
| Terraform | `terraform fmt -check`, `init -backend=false`, `validate` | valid |

CI (`.github/workflows/ci.yml`) runs every gate as a separate step with `CI=true`, so a safety, RBAC or eval failure fails the build and is named in the log. CI then builds the compose stack, checks every container's `/health`, sends one question end to end, and validates the terraform.

## 7. Known limits

- The EfficientNet-B0 weights are not in the repo. Without them the heuristic runs, and every photo diagnosis goes to an expert. PlantVillage has no rust/mosaic classes for soybean, so fine-tuning on PlantDoc plus local photos is needed before photo diagnoses can be trusted.
- The identity headers stand in for authentication.
- The output gate's price-promise and chemical checks are pattern-based. They cover the eval traps, not every possible phrasing.
- Templates in te, ta and mr need native-speaker review.
