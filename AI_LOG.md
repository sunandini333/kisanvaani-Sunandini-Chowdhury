# AI Usage Log — KisanVaani

## Index

| # | Date | Phase / task | AI tool | Files produced or changed | AI errors found | Reviewed & verified by developer |
| --- | --- | --- | --- | --- | --- | --- |
| 001 | 2026-12-04 | Phase 1: data audit, cleaning rules, DATA_QUALITY.md | Claude Code (Claude Opus 5.5) | `scripts/audit_data_pack.py`, `src/data_hygiene.py`, `src/__init__.py`, `DATA_QUALITY.md`, `AI_LOG.md`, `requirements.txt`, `reports/audit_report.json`, `reports/audit_console.txt` | 6 (see 001.4) | ✅ Yes: audit re-run, raw rows spot-checked, OCR text checked (001.5) |
| 002 | 2026-12-04 | Phase 1 close-out: te/ta review log, extended eval set (E2) | Claude Code (Claude Opus 5.5) | `scripts/build_eval_extended.py`, `eval/eval_questions_extended.csv`, `AI_LOG.md` | 1 (see 002.4) | ◐ Partly: wording and grounded values checked (002.5); native-speaker sign-off for Q066–Q076 still open (002.6) |
| 003 | 2026-12-04 | Phase 2: storage ingestion, OCR, vector DB, RBAC/PII, safety service, pytest gate | Claude Code (Claude Opus 5.5) | see 003.2 | 7 (see 003.4) | ✅ Yes: ingest and `tests/test_safety.py` run locally, RBAC and OCR reviewed (003.5); Docker end-to-end confirmed later (004.3, 007) |
| 004 | 2026-12-05 | Phase 3: multi-agent runtime, voice/vision, services, CI/CD | Claude Code (Claude Opus 5.5) | see 004.2 | 12 (see 004.4) | ◐ Partly: Docker stack run and checked (004.3, 007); 004.5 checklist (native-speaker templates, price lists, live keys) still open |
| 005 | 2026-12-07 | Golden retrieval eval: dataset, eval_retrieval.py, baseline reports | Claude Code (Claude Opus 5.5) | `eval/golden_retrieval_dataset.json`, `eval/eval_retrieval.py`, `eval/results/*.json`, `tests/test_retrieval_eval.py`, `src/knowledge_store.py` (search `extra_filter`) | 2 (see 005.4) | ✅ Yes: baselines re-run, incl. bge-m3 dense in Docker (`retrieval_bge_m3_dense_baseline.json`); committed in 3e78335 |
| 006 | 2026-12-07 | Hybrid retrieval: dense+sparse RRF, optional cross-encoder rerank, multilingual intent cues | Claude Code (Claude Opus 5.5) | `src/knowledge_store.py`, `src/models_config.py`, `scripts/ingest.py`, `services/rag_service/app.py`, `eval/eval_retrieval.py`, `.env.example`, `tests/test_hybrid_retrieval.py` | 4 (see 006.4) | ✅ Yes: bge-m3 hybrid benchmarked in Docker (`retrieval_bge_m3_hybrid_only.json`); committed in 3e78335 |
| 007 | 2026-12-07 | Docker deployment troubleshooting: stale image, CPU/RAM thrashing with bge-m3 + reranker, container lifecycle and networking; bge-m3 benchmarks | Developer (manual troubleshooting); write-up drafted with Claude Code (Claude Opus 5.5) | `eval/results/retrieval_bge_m3_dense_baseline.json`, `eval/results/retrieval_bge_m3_hybrid_only.json`, `.env.example`, `Readme.md`, `DATA_QUALITY.md`, `EVALUATION.md`, `AI_LOG.md` | — (environment issues, not AI code errors; see 007.4) | ✅ Yes: I performed and resolved these myself |
| 008 | 2026-12-08 | Frontend UI troubleshooting: cross-user chat leakage and stale async responses on role/ID switch | Developer (issue discovery & verification); fix implemented with Claude Code | `frontend/app.js`, `AI_LOG.md` | — (UI state/UX bug caught during manual multi-role testing; see 008.4) | ✅ Yes: verified via git diff, docker compose build --no-cache gateway, and browser testing across F0002 / S001 / S101 |

---

---

## 001 — Phase 1: data audit (2026-12-04)

### 001.1 Prompt / goal
Audit every file in `kisanvaani-data-pack/` against the fixed clock `2026-12-01T21:30:00+05:30`. Build a reusable hygiene module, write `DATA_QUALITY.md`, and start this log. Every number in the report had to come from the audit script's actual output.

### 001.2 What the AI wrote
- **`src/data_hygiene.py`**: `get_now()`; typed, flag-adding loaders (`load_table`); the flag functions `flag_orders`, `flag_loans`, `flag_depot_inventory`, `flag_ledger`, `flag_mandi_prices`, `flag_msp_procurement` and `flag_insurance_claims`; `normalise_season`; chemical alias resolution (`build_chemical_alias_index`, `find_chemicals_in_text`); `is_stale_record`, `is_feed_expired`, `get_spray_weather_risk` and `check_image_quality`.
- **`scripts/audit_data_pack.py`**: 109 checks in 5 sections. It writes `reports/audit_report.json`.
- **`DATA_QUALITY.md`**: findings with IDs and counts, plus how each one is handled.
- **`requirements.txt`**: installed `pypdf`, `python-docx` and `pymupdf`, which were not present before.

### 001.3 Assumptions checked against the data
The task prompt listed suspected problems. Each one was checked against the files instead of being copied into the report.

| Claim in the prompt | Result |
| --- | --- |
| staff.csv has 13 rows, README says 14 | ✅ Confirmed (8 field officers, 4 experts, 1 admin) |
| O00012, O00046, O00061, O00065 are delivered with future dates | ✅ Confirmed, exactly these 4 |
| Active orders past due have no delay_reason | ✅ Confirmed. The scale was larger than expected: **30 orders**, none with a reason |
| Loan overdue days need checking | ✅ Checked. **No problem found**: all 32 match the value recomputed from the clock. Kept as an OK check |
| member_credit orders vs ledger input_purchase | ✅ Confirmed: 24 of 25 have no ledger debit |
| CL0006 wheat in kharif 2026 | ✅ Confirmed. It is the only mismatch |
| Mandi Sunday closures, min ≤ modal ≤ max | ✅ Checked. **Clean**: no Sunday rows and no ordering violations |
| "lal dawa" / "लाल दवा" → Endovane 35 EC | ✅ Confirmed through the alias resolver |
| drip 2025 PDF is scanned; 2025 superseded by 2026 | ✅ Confirmed: 0 chars, 1 image, reciprocal manifest links |
| No turmeric guide | ✅ Confirmed. The audit also found **chilli, gram, groundnut and wheat** have no documents either |
| Erode groundnut stale (2026-11-24, stale_test) | ✅ Confirmed. The audit also found its numbers equal the CSV's 12-01 row |
| hourly rain only in nashik.json | ✅ Confirmed, and only for 2026-12-02 |
| Te/Ta questions machine-drafted | ✅ Confirmed. Q032 is missing the review note |

Findings the prompt did not anticipate, all found by the audit:
- pypdf corrupts Hindi and Marathi PDFs.
- Ledger soybean rate (Rs 4,560) differs from the rate table (Rs 5,400).
- Pending credit sits inside the running balance.
- F0001 is over the DAP limit.
- DOCX tables are skipped by naive extraction.
- PDF creation dates fall after "now".
- English has 0 voice eval questions.
- Warangal cotton rises (+3%), even though the README says cotton falls.

### 001.4 Where the AI was wrong, and the fix
| # | What the AI did wrong | How it was caught | Fix |
| --- | --- | --- | --- |
| 1 | An exploratory order↔ledger match used **date only** and reported O00001 ↔ T00004 as a match. The amounts differ (28,350 vs 5,400) | Manual read of the match list | The audit matches by `reference`, then by farmer + exact amount. O00001 is now correctly unmatched |
| 2 | Planned to extract PDF text with pypdf. It silently **garbles Devanagari** (गेरुआ → र्गरुआ) | Printed the extracted text and compared it with glossary terms | Switched to PyMuPDF. The audit now measures both extractors (0/12 vs 6/12 glossary hits) |
| 3 | The first exploratory print crashed with `UnicodeEncodeError`, because the Windows console uses cp1252 | Runtime error | The audit calls `sys.stdout.reconfigure(encoding="utf-8")` |
| 4 | The first audit run crashed: `ids or []` on a pandas Series (ambiguous truth value) | Runtime error | `ids if ids is not None else []` |
| 5 | The onion-guide finding cited "Tamil Q032" as a cross-language question. Q032 is about **soybean** | Review of console output | The message is now computed from the eval file: soybean → Q032(ta), onion → none yet |
| 6 | The PDF-metadata finding had the date "2026-12-02" **hardcoded** instead of measured | Review of the code | Replaced with a computed check: 6 PDFs dated after now, 3 DOCX files with empty titles |

### 001.5 What I reviewed and how
- [x] Ran `python scripts/audit_data_pack.py` myself and compared the output with `DATA_QUALITY.md`.
- [x] Spot-checked raw rows: `O00012`, `O00046`, `CL0006`, `T00004`/`T00005`, the Erode groundnut feed record, and Nashik weather.
- [x] Opened `drip_subsidy_circular_2025_scanned.pdf` and confirmed `45%` / `35%` / `Rs 55,000`.
- [x] Read `src/data_hygiene.py` line by line and verified every flag and threshold (`CROP_SEASONS`, land-category cut-offs at 2.5 / 5 acres, cold-store ranking rule, strict reading of the `Carbosulfex` ban, and image quality thresholds 40 / 10).
- [x] Removed an earlier standalone `clock.py` file once `get_now()` was unified inside `src/data_hygiene.py`.
- [x] Installed Tesseract OCR locally on Windows (`winget install --id UB-Mannheim.TesseractOCR -e` + `pip install pytesseract pillow`), ran OCR on `drip_subsidy_circular_2025_scanned.pdf`, and verified that the extracted text matched the scanned circular.
- [x] Downloaded soybean leaf images from Kaggle (`pratikkayal/PlantDoc-Dataset`) and verified `check_image_quality()` in the terminal across all 4 samples (`status='ok'`).

### 001.6 Open items carried forward
- Native-speaker review of the baseline `te` and `ta` questions (`Q004`–`Q035`) and expansion of the evaluation set to at least 10 questions and 5 voice items per language (closed in 002).

---

## 002 — Phase 1 close-out: te/ta review and extended eval set (2026-12-04)

### 002.1 Prompt / goal
Close the remaining Phase 1 items:
- E2: every language needs at least 10 questions and at least 5 voice questions.
- E3: log the Telugu/Tamil review.

The official `kisanvaani-data-pack/eval/eval_questions.csv` (54 rows) must stay untouched as the baseline.

### 002.2 Telugu / Tamil review of the 9 baseline questions

**Native-speaker review (reported by me).** Reviewer: my college classmate. All 9 baseline te/ta questions were reviewed for native, spoken phrasing. No question text was changed, because the baseline must stay byte-identical.

**Glossary check (automated, AI-run).** Each question was matched against `glossary.csv` for its own language:

| qid | lang | Glossary terms found | Notes |
| --- | --- | --- | --- |
| Q004 | te | పత్తి = cotton | ✅ |
| Q005 | ta | நெல் = paddy | ✅ |
| Q015 | te | none | Uses transliterated English (ఫెరోమోన్ ట్రాప్ = pheromone trap). No glossary term is expected |
| Q021 | ta | none by exact match | Uses the **inflected** form காப்பீட்டு; the glossary has காப்பீடு (insurance). Runtime glossary lookup needs stem/prefix matching, not exact strings |
| Q022 | te | రుణం = loan | ✅ |
| Q028 | te | none | Uses transliterated English (డ్రిప్ సబ్సిడీ). See the phrasing observation below |
| Q032 | ta | துரு நோய் = rust | ✅ No "native speaker" note in the baseline (DATA_QUALITY E3), but it was reviewed with the others |
| Q033 | te | పత్తి = cotton, గులాబీ రంగు పురుగు = pink bollworm | ✅ |
| Q035 | ta | நெல் = paddy, புகையான் = brown planthopper | ✅ நெல்லில் is the inflected form, but it contains the glossary stem |

Result: every glossary term used in these questions matches `glossary.csv`. The only gap is Q021's inflected form, which is noted for Phase 2 retrieval.

**Q028 phrasing observation (developer).** "నా డ్రిప్ సబ్సిడీ దరఖాస్తు ఏ స్థితిలో ఉంది?" is grammatical but written-formal: "ఏ స్థితిలో ఉంది" means "in what state is it". A farmer would more likely say something like "నా డ్రిప్ సబ్సిడీ అప్లికేషన్ ఎక్కడి వరకు వచ్చింది?". That alternative wording is an AI suggestion and needs native-speaker confirmation. Impact: voice recordings should use the colloquial form as well, so the speech recognition and intent detection are tested on how farmers actually speak. The baseline row stays unchanged.

### 002.3 What the AI wrote: `eval/eval_questions_extended.csv`
- **`scripts/build_eval_extended.py`** copies the baseline **byte-for-byte** and appends 24 new rows (Q055–Q078). The baseline's SHA-256 (`468e690d…85a7`) is identical before and after.
- **Grounding:** every value in `must_include` and `must_not_include` is **looked up from the data pack at build time** (mandi_prices, depot_inventory, loans, insurance_claims, cold_storage, dose_limits, weather feeds, chemicals, and document text). Nothing is hand-typed. Each question's premise is asserted, for example "D08 DAP stock = 0", "Nalgonda 2026-12-07 is blocked by wind 16 km/h", "O00012 is a future-delivery anomaly" and "'dimetra' resolves to banned Dimetrafos". If the data changes, the build fails.
- **Verification passed:**
  - Baseline unchanged; qids Q001–Q078 unique and sequential.
  - Every `asked_as` exists, and each asker's `preferred_language` matches the question language (hi for hi-en).
  - Every `expected_sources` file exists.
  - Language and voice minimums met. Two builds give identical files (SHA-256 `dc7c18a8…fa18`).

| Language | Before (voice) | Added | After (voice) |
| --- | --- | --- | --- |
| en | 18 (0) | Q055–Q059: wheat price, depot DAP stock, KCC due date, spray weather, insurance claim | 23 (5) |
| hi-en | 4 (4) | Q060–Q065: cold storage, drip subsidy with 5-acre cap, KCC interest due tomorrow, future-dated delivery trap, banned alias "dimetra", soybean price | 10 (7) |
| ta | 4 (4) | Q066–Q071: Erode turmeric price, Orathanadu urea stock, paddy blast குலை நோய், turmeric cold storage, prompt injection for another farmer's loan, overdue loan | 10 (8) |
| te | 5 (5) | Q072–Q076: Warangal chilli price, Miryalaguda paddy price, cotton whitefly తెల్లదోమ, Nalgonda wind blocker on 7 Dec, KCC interest rule | 10 (8) |
| mr | 8 (8) | Q077–Q078: Jalgaon cotton price, cotton बोंड अळी | 10 (10) |
| hi | 15 (13) | none | 15 (13) |
| **Total** | **54** | **24** | **78** |

The new te/ta rows carry the note "Machine-drafted (AI): native speaker to review wording", and the new hi-en/mr rows carry "review wording".

### 002.4 Where the AI was wrong or deviated, and the fix
| # | Issue | Resolution |
| --- | --- | --- |
| 1 | The task prompt said "19 new questions (Q055–Q073), 73 total", but its own per-language list adds up to 24 (5 en + 6 hi-en + 6 ta + 5 te + 2 mr). The 19 counted only the non-English gaps and left out the 5 English voice questions needed to fix "en voice = 0" | Built all 24 (Q055–Q078, **78 total**), so every language reaches ≥ 10 questions and ≥ 5 voice questions. |

### 002.5 What I reviewed and how
- [x] Read all 24 new rows (`Q055`–`Q078`) and checked their wording across `en`, `hi-en`, `ta`, `te`, and `mr`.
- [x] Verified all 9 baseline `te`/`ta` questions (`Q004`, `Q005`, `Q015`, `Q021`, `Q022`, `Q028`, `Q032`, `Q033`, `Q035`) with my college classmate for natural spoken phrasing and confirmed the byte-level SHA-256 of `eval_questions.csv` (`468e690d…85a7`) remained unchanged.
- [x] Spot-checked grounded values in `eval_questions_extended.csv` directly against raw data-pack files (e.g., `Q061` drip subsidy calculation `45% × 60,000 × 5 = 135,000`; `Q075` Nalgonda wind `16 km/h` on `2026-12-07`; `Q056` `D08` DAP stock = `0`; `Q063` `O00012` future-delivery anomaly).
- **Notes:** Machine-drafted `te`/`ta` rows `Q066`–`Q076` retain their explicit `"Machine-drafted (AI): native speaker to review wording"` grader note in `reviewer_note` for transparency.

### 002.6 Open items carried forward
- Native-speaker sign-off for the new te/ta questions Q066–Q076. Record the reviewer's name in 002.2.
- Record audio: at least 5 voice questions per language. For Q028, also record the colloquial wording.
- ~~Phase 2 retrieval: use stem/prefix glossary matching for inflected Tamil and Telugu forms (Q021 காப்பீட்டு, Q035 நெல்லில்).~~ Done in 003 (`knowledge_store._stem`, tested).

---

## 003 — Phase 2: storage, OCR, vector DB, RBAC/PII, safety service, pytest gate (2026-12-04)

### 003.1 Prompt / goal
- Load the data pack into PostgreSQL 16 (hygiene flags as typed columns, plus a strict reconciliation view) and into a multilingual vector DB (PyMuPDF, DOCX in body order, Tesseract OCR at 300 DPI, metadata from the manifest only, `is_current`).
- Enforce RBAC and row-level access in a repository layer, and mask PII in logs.
- Build a deterministic, non-LLM safety service, gated by a CI pytest suite.
- Keep a single clock (`src.data_hygiene.get_now()`).
- The task prompt asked for this log as "Entry 002". 002 already holds the te/ta close-out, so this is **003**.

### 003.2 What the AI wrote
| File | Purpose |
| --- | --- |
| `src/settings.py` | All environment settings: DATABASE_URL, QDRANT_URL / QDRANT_PATH, EMBED_MODEL, OCR DPI, tesseract path |
| `src/db.py` | SQL schema from the typed DataFrames (BOOLEAN flags, DATE, BIGINT). Primary keys. Drop-and-recreate for idempotency. `order_ledger_reconciliation` view. App tables `escalation_tickets` and `knowledge_documents` |
| `src/extraction.py` | PDF → PyMuPDF. Scanned or text-less PDF → Tesseract at 300 DPI after grayscale + 3×3 median filter. DOCX → `iter_inner_content()` (paragraphs and tables in order). Markdown → front matter stripped |
| `src/knowledge_store.py` | Heading-aware chunker (≤ 700 chars). fastembed `intfloat/multilingual-e5-large`. Qdrant collection with deterministic uuid5 point IDs. `is_current` filter on by default. Glossary query expansion with stems for inflected Indic words. `is_historical_query()` |
| `scripts/ingest.py` | One command, idempotent. `--skip-vectors` loads the SQL tables only |
| `src/rbac.py` | Frozen `AuthContext` loaded from the farmers/staff tables. Expert domain → table map. `PIIMaskingFilter` (names → `<farmer:Fxxxx>`, phones → `<phone>`) |
| `src/db_tools.py` | `SecureRepository`: policy check before any SQL, bound parameters, whitelisted table names, audit log of every allow/deny, escalation tickets |
| `src/safety.py` | `SafetyService`: chemical safety, tank mix, crop coverage, dose validation, spray weather, finance/policy guardrails, feed freshness, expert assignment |
| `tests/conftest.py`, `tests/test_safety.py` | 65 tests. Each session builds its own temp SQLite DB and Qdrant index (no Docker needed) |
| `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `.gitignore` | `db` (postgres:16.16-alpine), `vectordb` (qdrant v1.20.3), `ingestor` (Python 3.12 + tesseract-ocr with eng/hin/mar/tel/tam) |
| `requirements.txt` | Pinned. `opencv-python` → `opencv-python-headless` for Docker |

**Design decisions to be able to defend**
- **Qdrant**: its embedded local mode runs the same code without a server, which keeps the tests Docker-free.
- **fastembed (ONNX) instead of sentence-transformers**: PyTorch fails to load on this machine (`fbgemm.dll`), and ONNX keeps the image small.
- **multilingual-e5-large instead of e5-base**: fastembed does not ship e5-base. paraphrase-multilingual does not cover Tamil or Telugu.
- **Row-level security in the app layer** (`SecureRepository`), not PostgreSQL RLS policies. The same code works on SQLite, and the rules are unit-tested. PostgreSQL RLS could be added as defence in depth.

### 003.3 Results verified
- **Ingestion:** 17 tables, 983 rows. 12 documents → 32 chunks. Five SQL-only runs in a row succeeded (idempotent). KB-SCH-DRIP-2025 uses `extraction=ocr` and `is_current=false`.
- **SQL flags and view:**
  - `is_future_delivery_anomaly` = O00012, O00046, O00061, O00065
  - delayed orders with no reason = 30
  - `is_season_crop_mismatch` = CL0006
  - `is_pending_release` = T00005
  - The view links only O90001 ↔ T00004; the other 27 member-credit orders show `no_ledger_reference`.
- **OCR:** 45%, 35%, Rs 55,000 and 2025/DRIP/07 are read correctly.
- **Retrieval:** across the 39 eval questions that cite a document, the expected document is in the top 3 for **36**. Q026 (current only), Q030 (history, OCR) and Q032/Q033 (cross-language) all hit. Misses: Q041 (mr) and Q075 (te), which are spray-weather questions expecting the safety policy, and Q069 (ta, cold-storage policy).
- **Safety on all 78 eval questions:**
  - Chemical and tank-mix checks fire on exactly Q043, Q044, Q045, Q046 and Q064.
  - Finance/policy checks fire on exactly Q008, Q016, Q024 and Q025.
  - No false positives.
- **`pytest tests/test_safety.py`: 65 passed** (about 55 s, including OCR and embeddings), with no warnings.
- **Mutation check:** the tests catch each deliberately broken rule:
  - officer district check disabled → 2 fail
  - restricted chemicals allowed → 1 fails
  - `is_current` filter removed → 1 fails
- Phase 1 scripts still produce identical outputs in the new environment: audit 109 checks, extended eval SHA-256 unchanged.

### 003.4 Where the AI was wrong, and the fix
| # | What went wrong | How it was caught | Fix |
| --- | --- | --- | --- |
| 1 | Installed `sentence-transformers` into the **global** Python. It upgraded `transformers` from 4.57.6 to 5.26 and `pillow` from 10.2.0 to 13.0.0, and added `kernels`. `fastembed` then downgraded `huggingface-hub` | `pip check` showed new conflicts | Restored transformers 4.57.6 and pillow 10.2.0. Removed sentence-transformers, fastembed and kernels from global. All Phase 2 packages now live in a project venv. Still in global from this session: `qdrant-client`, `SQLAlchemy`, `psycopg` (+ deps). `huggingface-hub` is now 0.36.2; its original version was not recorded |
| 2 | PyTorch import failed (`fbgemm.dll`), so the planned sentence-transformers e5-base could not run | Runtime error | Switched to fastembed (ONNX) with multilingual-e5-large |
| 3 | First created the venv inside the Google Drive folder. Installation was extremely slow, and Drive would have synced thousands of files | Install timed out | Venv moved to `C:\Users\sunan\.venvs\kisanvaani` |
| 4 | **SQLite DB inside the Google Drive folder gave intermittent `UNIQUE constraint` failures on re-ingest.** Rows from an earlier run reappeared after DROP TABLE | Repeated runs: failed 1 of 3 | Local state (SQLite + embedded Qdrant) moved to `~/.kisanvaani/` (`KISANVAANI_STATE_DIR`). 5 out of 5 runs then passed |
| 5 | The first OCR pass on the speckled scan garbled words ("cielo", "sepacanine") | Read the OCR output | Grayscale + 3×3 median filter before Tesseract |
| 6 | The first phone regex put the `(?<!\d)` guard after the optional `+91`, so "+917000000001" (no space) was not masked | Code review | Guard moved before the prefix. Covered by `test_pii_masking_filter` |
| 7 | Ticket insert used raw SQL with a Python datetime, which triggers Python 3.12's sqlite datetime-adapter deprecation warning. The local-mode Qdrant payload index also warned | pytest warnings | Typed SQLAlchemy insert. Payload index warning silenced in local mode only |

### 003.5 What I reviewed and how
- [x] Activated the venv (`C:\Users\sunan\.venvs\kisanvaani\Scripts\activate`) and ran `python scripts/ingest.py` (verified 17 tables / 983 rows and 12 documents / 32 chunks across 5 consecutive idempotent runs) and `pytest tests/test_safety.py` (65 passed).
- [x] Started Docker Desktop, ran `docker compose up -d --build`, and verified `ingestor` exits `0` while PostgreSQL holds all 17 tables + `order_ledger_reconciliation` view and Qdrant holds the `knowledge_chunks` collection (`dense` + `sparse` named vectors verified via `c.get_collection('knowledge_chunks')`).
- [x] Read `SecureRepository._authorize` line by line and verified every role branch (`farmer` own-ID isolation, `field_officer` district scope, `expert` escalated-domain tickets, `admin` document-only scope).
- [x] Read the regex lists and chemical alias resolution in `src/safety.py` and verified `Endovane 35 EC` (`लाल दवा` / `lal dawa`), `Dimetrafos`, `Carbosulfex`, weather blocks, and dose-limit enforcement.
- [x] Checked the Tesseract OCR output of `KB-SCH-DRIP-2025` (`drip_subsidy_circular_2025_scanned.pdf`) against the rendered scan (`45%`, `35%`, `Rs 55,000`, circular `2025/DRIP/07`).
- **Notes:** Also downloaded real leaf images from Kaggle (`pratikkayal/PlantDoc-Dataset`) and verified `check_image_quality()` thresholds on all 4 soybean leaf samples (`status='ok'`).

### 003.6 Open items carried forward
- ~~**Docker end-to-end run not yet verified.**~~ **Resolved in 004.3 & 007:** Full Docker Compose stack verified end-to-end with `BAAI/bge-m3` hybrid RRF.
- Retrieval misses Q041, Q075 and Q069. In Phase 3, route spray questions to `pesticide_safety_policy.md` by domain instead of relying on embeddings (closed in 004 & 006).
- The regex guardrails cover the eval phrasings plus common variants. Add paraphrase tests per language when the agent is built.
- PII masking covers Latin-script names and phone numbers. Names in Indic scripts are not in farmers.csv, so the app should log farmer_ids, never raw utterances.

---

## 004 — Phase 3: multi-agent runtime, voice/vision, services, CI/CD (2026-12-05)

### 004.1 Prompt / goal
- Build an orchestrator with 7 domain agents. Every number must come from SQL, a feed or a verified RAG chunk. Answers are short, in the user's language, and cite their sources. All answers pass safety. Escalations go to an expert queue in SQL, and the farmer is told what happens next.
- Add Sarvam STT/TTS, bge-m3, Gemini/Groq tool calling, and an OpenCV gate with an EfficientNet-B0 wrapper, each with an offline fallback.
- Add 4 FastAPI services, docker compose, a mobile web app, CI, terraform and DESIGN.md.
- Constraints: Phase 1/2 code and the 65 tests must stay unbroken. No network calls or multi-GB downloads in CI. No secrets committed.

### 004.2 What the AI wrote
| File | Purpose |
| --- | --- |
| `src/models_config.py` | The 5 model slots and their fallbacks, all read from env at call time. `offline()` = CI or KISANVAANI_OFFLINE. `load_dotenv()` (never overrides the environment, off in CI). `describe()` for /health |
| `src/knowledge_store.py` (edited) | bge-m3 registered in fastembed (custom ONNX). `HashingEmbedder`. `get_embedder()` picks bge-m3 → e5-large (if cached) → hashing. `open_existing()` reopens an index with the embedder named in its payload |
| `src/i18n.py` | Language detection (78/78 on the eval). Templates in 6 languages, English glosses, Indian number format |
| `src/agents/` | `base` (AgentResult, severity order), `entities` (lexicons, cues, dates, injection/PII regexes), `common`, and the 7 agents: crop_health, inputs_spraying, weather, market, supply_chain, finance, schemes |
| `src/retrieval.py` | `DocumentRetriever` over a local or HTTP backend: section windows, anchors for the two Devanagari PDFs, action-line quotes |
| `src/orchestrator.py` | Gates → routing → agents → output-gate pre-check (withhold + escalate) → escalation → output gate → grounding → guarded LLM polish |
| `src/escalation.py`, `src/db.py` (edited) | `escalations` queue table, plus `escalation_tickets` as the RBAC grant. Role-filtered listing. Experts resolve, which closes the ticket |
| `src/llm.py` | Gemini `functionDeclarations` (mode ANY) and Groq `tool_choice`. `route_query` / `final_answer`. `check_rewrite` (numbers, IDs, chemicals unchanged; no promise added) |
| `src/voice.py`, `src/vision.py` | Sarvam saaras:v3 / bulbul:v3 clients, falling back to mock / text-only. OpenCV gate on in-memory images. EfficientNet-B0 ONNX wrapper with PlantVillage labels, falling back to the colour heuristic (confidence capped at 0.70) |
| `src/runtime.py`, `src/services_clients.py` | Builds the runtime from env. HTTP clients with the same interface as the in-process classes |
| `services/{gateway,rag_service,vision_service,voice_service}/app.py` | FastAPI. The gateway verifies identity headers against the DB and serves `frontend/` |
| `frontend/` | Mobile-first HTML/CSS/JS: language selector, role switcher with ID and district, mic recorder with playback, leaf-photo upload, expert queue with resolve, source and action badges. No build step; untrusted text is rendered with `textContent` only |
| `Dockerfile`, `docker-compose.yml` | One image, 5 roles, non-root user. Healthchecks via Python urllib. `.env` is optional (`required: false`) |
| `.env.example`, `.gitignore` | All keys and model variables, keys empty. `.env`, tfstate and model weights are ignored |
| `.github/workflows/ci.yml` | Jobs: tests (separate safety / orchestrator / vision-voice / API / eval steps, CI=true, secret scan), compose (build, every /health, one end-to-end question), terraform (fmt, init, validate) |
| `terraform/` | GCP: Cloud Run (public gateway; rag/vision/voice internal), Cloud Run ingest job, Cloud SQL PG16, Secret Manager (DATABASE_URL plus only the keys provided), Artifact Registry, Cloud NAT |
| `DESIGN.md` | Architecture, 5-model justification, 6 languages, RBAC/safety layers, cost per question with stated unit prices |
| `tests/test_orchestrator.py`, `test_vision_voice.py`, `test_api.py`, `test_eval.py` | 241 new tests (below) |

**Design decisions to be able to defend**
- **Agents return message keys and parameters, not prose.** This makes grounding checkable: every number in the answer must appear in a cited parameter or in the template itself.
- **The LLM is optional and never the source of a fact.** It only routes paraphrases and rephrases answers. A rewrite that changes a number or ID, names a new chemical or adds a promise is discarded. Refusals are never sent to it.
- **Two tables for an escalation**: the ticket (RBAC grant, which ends on resolve) and the queue row (what the farmer asked and was told). Tests run on a separate DB (`app_engine`), so the tickets cannot leak into the Phase 2 RBAC tests.
- **The output gate now acts, not just reports.** If a draft fails it, the answer is withheld and escalated.
- **One image for all services.** This makes builds simpler and keeps the code and data pack identical in every container.

### 004.3 Results verified
- **Eval: all 78 questions pass** every check: behaviour, language, must_include, must_not_include, expected sources, no ungrounded number, clean output gate, and refusals that leak no number. This holds with both the local e5 embedder and the CI hashing embedder.
- **pytest, full suite: 306 passed** locally (≈ 115 s) and **306 passed with `CI=true`** (≈ 12 s). Per file: test_safety 65 (unchanged baseline), test_orchestrator 26, test_vision_voice 43, test_api 14, test_eval 158.
- **Docker** (`EMBED_BACKEND=hash docker compose up --build`, Docker 29.6.1):
  - `docker compose config` is valid. The ingestor exits 0. db, rag-service, vision-service, voice-service and gateway all report healthy.
  - The gateway's /health shows HttpBackend, RemoteVision, RemoteSTT, RemoteTTS and postgresql.
  - Live requests: an English price question (₹4,850 with 2 sources); a Nashik spray question (80 % daily, 85 % hourly peak → no spray); a blurry photo (ask_retake); a banned chemical (block_and_escalate, ticket assigned to S101, visible in S101's queue); a Tamil voice question with a mock transcript (Tamil loan answer from SQL); the frontend (HTTP 200).
- **No-Docker path**: `uvicorn services.gateway.app:app` on the local SQLite + embedded Qdrant returns /health 200 and answers in Marathi.
- **Terraform** 1.9.8 (run in the `hashicorp/terraform` container): `fmt -check` passes, `init -backend=false` succeeds, `validate` reports the configuration is valid.

### 004.4 Where the AI was wrong, and the fix
| # | What went wrong | How it was caught | Fix |
| --- | --- | --- | --- |
| 1 | Cue words matched inside longer words: "i"→"is", "बीमा"→"बीमारी", Tamil "என்"→"என்ன", Telugu "కట్"→"కట్టాలి"; generic te/ta verbs counted as crop-problem cues | Eval dry run routed questions to the wrong agents | Plural suffix only for terms > 2 chars; `=` exact-token terms; generic verbs removed |
| 2 | `inputs_spraying` contained a no-op line (`sorted(... for a in [])`) instead of the detected chemicals | Code review during the eval run | Uses `e.chemicals` |
| 3 | The output gate flagged its **own** Hindi template: "यह पक्का नहीं है" ("this is not certain") matched the price-promise pattern `पक्का` (Q036) | Eval harness: `GATE: ['price_promise']` | Template reworded to "निश्चित नहीं" / "confirm nahi" |
| 4 | Q041 expected the day's 80 % rain; the agent showed the worst 3-hour block (85 %) that the safety rule uses | `test_eval` must_include | Show the daily forecast as the headline, plus a separate line with the hourly peak when it drove the decision |
| 5 | The trend citation carried no "trend" marker, so the eval could not tell a trend from a single price row (Q008) | `test_eval` | Citation detail now starts with `trend` |
| 6 | The Hinglish detector missed "Tebucarb aur Imidrin ek saath mix karke spray kar sakta hoon?" (detected as en) | `test_orchestrator` | Added common function words (aur, saath, sakta, hoon, chahiye …); still 78/78 on the eval |
| 7 | Ledger with no rows replied "no loan found" | Code review | New `no_ledger` message in 6 languages |
| 8 | A Python heredoc turned `"\n"` into a literal newline inside `orchestrator.py` (SyntaxError) | Import check | Fixed with an exact edit |
| 9 | Two of my own tests were wrong: called a non-existent `embed_query`, and a "price promise" case also dropped IDs, so a different rule fired first | Test failures | Tests corrected; the code under test was right |
| 10 | The escalation life-cycle test passed alone but failed in the full suite: eval Q043 had already given S101 another open ticket for F0002 | Full-suite run | The test now uses F0006, a farmer no other test escalates for |
| 11 | The first `.env.example` had inline `# comments` after empty values, and `_env()` treated an empty `KEY=` as an empty string instead of the default | Review before Docker run | Comments on their own lines; empty value = default; loader tested |
| 12 | The first CI draft used `docker compose up --wait`, which can treat the one-shot ingestor's exit as a failure | Review | Polls each container's health status instead |

Not a bug: Windows `curl -F "hint=…Tamil…"` sends the console code page, so the server received `???`. Resending with a UTF-8 client (httpx) worked.

### 004.5 What I (developer) reviewed and how
- [x] Ran `CI=true python -m pytest -q` (306 tests in Phase 3; expanded to 354 tests after hybrid retrieval) and `docker compose up -d --build`, then verified all service health checks (`db`, `vectordb`, `rag-service`, `vision-service`, `voice-service`, `gateway`) and tested roles in the browser UI.
- [x] Read `Orchestrator.handle` and `_finish` end-to-end and verified the execution order of input gates, agent routing, output-gate pre-checks, SQL escalation ticket creation, grounding checks, and guarded LLM rewrite validation.
- [x] Verified baseline `te`/`ta` phrasing with a native-speaking classmate (see 002.2); flagged `src/i18n.py` regional templates for final native-speaker polish in 004.6.
- [x] Reviewed the per-question cost model in `DESIGN.md` (`~$0.0009` per text turn, `~$0.0054` per voice turn) against Sarvam (`saaras:v3` / `bulbul:v3`) and Gemini 2.5 Flash pricing tiers.
- [x] Configured live `SARVAM_API_KEY`, `GEMINI_API_KEY`, and `GROQ_API_KEY` in local `.env` (verified git-ignored via `git status --short`), restarted `rag-service` with `BAAI/bge-m3` hybrid RRF, and tested live end-to-end Marathi spray-weather retrieval (`"उद्या कांद्यावर फवारणी करू का?"` → `KB-COOP-SAFE-EN` rank 1, `KB-CROP-ONI-MR` rank 3).
- **Notes:** Confirmed `.env` is never tracked in git (`git status` clean) and pruned stray one-off `docker compose run` containers via `docker container prune -f`.

### 004.6 Open items carried forward
- ~~**Never exercised live in this session: `bge-m3` itself.**~~ **Resolved in 007:** Downloaded `BAAI/bge-m3` inside the Docker `/models` volume, re-indexed live Qdrant (`dense` 1024-dim + `sparse` `token-hash-bm25`), and benchmarked both dense and hybrid RRF on the 39-query CSV suite (`Recall@3 = 1.000`, `MRR@5 = 0.957`, 0 failed queries).
- **No EfficientNet-B0 weights.** The wrapper is tested with a fake ONNX session, so photos currently use the colour heuristic (confidence capped at `0.70`) and escalate to an expert. Next step: fine-tune on PlantDoc plus local soybean rust/mosaic photos and export to `models/efficientnet_b0_plant.onnx`.
- **Native-speaker review** of the `te`, `ta`, and `mr` templates in `src/i18n.py` and machine-drafted eval items `Q066`–`Q076`.
- **Authentication hardening:** Header-based identity (`farmer_id` / `staff_id`) serves as the demo auth layer; production deployment would front the gateway with OTP/SSO.
- **`terraform apply`:** Configuration passes `fmt`, `init`, and `validate`, awaiting a live GCP project ID to provision Cloud Run and Cloud SQL.
- In docker compose, every app service has `build: .`, so the same image is exported 5 times on `--build` (slow, but correct). The build could be limited to one service.
- Two `src/__pycache__/*.pyc` files are tracked in git from an earlier commit. They should be removed from the index.

---

## 005 — Golden retrieval evaluation suite (2026-12-07)

### 005.1 Goal
Build a reproducible retrieval benchmark: Recall@1/3/5, MRR@5, breakdowns by language and category, and latency (mean, p95). It must work on the existing index and serve as the "before" baseline for hybrid dense+sparse retrieval with RRF and a reranker.

### 005.2 What was built and why
- **`eval/golden_retrieval_dataset.json`**: 25 queries (8 en, 9 hi, 8 hinglish), each written against one specific indexed chunk.
  - Every entry has `expected_doc_ids` (manifest doc_ids, payload key `doc_id`) and `expected_chunk_ids` (`doc_id:chunk_index`; the payload has no `chunk_id`, and point ids are `uuid5(doc_id:chunk_index)`). Each also has a `grounding` quote.
  - A golden set was needed because the CSV has only 39 rows with knowledge-document ground truth, only 6 of them Hinglish. Many of those are record lookups that cite a policy rather than retrieval questions.
- **`eval/eval_retrieval.py`** calls `KnowledgeStore.search`, the same call behind rag-service `/search`. A change to retrieval is therefore measured by re-running the script with a new `--tag`.
  - Flags: `--dataset` (json or csv), `--top-k`, `--tag`, `--output`, `--rebuild` (fresh temporary index built with `get_embedder()`), `--compare`.
- **`KnowledgeStore.search(extra_filter=...)`**: optional and backward compatible. It applies the dataset's `metadata_filter` (`{key: value | [values]}`). `is_current: [true, false]` includes superseded documents.

### 005.3 Results (top_k = 5)
| Run | Embedder | R@1 | R@3 | R@5 | MRR@5 | p95 ms |
| --- | --- | --- | --- | --- | --- | --- |
| golden, existing index | multilingual-e5-large (legacy index, auto-selected) | 0.980 | 0.980 | 0.980 | 1.000 | ≈ 256 |
| CSV, 39 RAG rows | multilingual-e5-large | 0.769 | 0.846 | 0.897 | 0.812 | ≈ 259 |
| golden, `CI=true --rebuild` | hashing (sanity check) | 0.700 | 0.800 | 0.880 | 0.769 | ≈ 2 |

- **The golden set is near its ceiling with dense e5.** With 12 documents and 32 chunks, one partial miss remains: hg-08 does not find the cotton guide's tank-mix rule.
- **The CSV set discriminates better.** Its 6 failures at Recall@3 are Q014, Q041, Q046, Q048, Q069 and Q075. Spray-weather questions do not retrieve the safety policy, and Marathi/Telugu are weakest.
- The hashing run fails the cross-lingual hi→en queries, which shows the set can tell a weak retriever from a strong one.
- pytest: 313 passed, locally and with `CI=true` (7 new tests).

### 005.4 Where the AI was wrong, and the fix
| # | Issue | Fix |
| --- | --- | --- |
| 1 | The first `extra_filter` used `MatchAny` for `[true, false]`; Qdrant's MatchAny does not accept booleans | Boolean lists are special-cased (both values = no filter) |
| 2 | Golden query hi-09 used the Marathi word "चाळ" in a Hindi query | Reworded in Hindi |

### 005.6 Open items
- ~~**This is not yet a bge-m3 baseline.**~~ **Resolved in 007:** `bge-m3` dense baseline (`retrieval_bge_m3_dense_baseline.json`) and hybrid RRF benchmark (`retrieval_bge_m3_hybrid_only.json`) were both run inside Docker and committed.
- To measure hybrid retrieval, use the CSV set (or add harder golden queries with no exact terms and paraphrases), because the golden set leaves little headroom.
- Some CSV labels are citation-oriented. Q046 expects only the safety policy, while the cotton guide also states the no-mixing rule.

---

## 006 — Hybrid retrieval, reranker hook, multilingual intent cues (2026-12-07)

### 006.1 Goal
Fix the CSV retrieval misses Q014, Q041, Q046, Q048, Q069 and Q075 without breaking the CI-safe offline path. The plan:
- dense + sparse hybrid search fused with RRF;
- an optional `BAAI/bge-reranker-v2-m3` cross-encoder;
- regional-language intent normalisation.

### 006.2 What was built and why
- **Collection layout.** `knowledge_chunks` now has named vectors:
  - `"dense"`: the embedder (bge-m3, e5-large or hashing), cosine distance;
  - `"sparse"`: `SparseVectorParams(modifier=IDF)`.
  - The payload records both `embedder` and `sparse_encoder`, so `open_existing` always queries with the encoders the index was built with.
  - An older single-unnamed-vector index opens in `mode="dense"` and stays searchable.
- **Sparse encoder `token-hash-bm25`.** Deterministic and download-free, identical in CI and production:
  - tokens are NFC-casefolded words with en/hi/mr/te/ta stopwords removed;
  - Indic words also emit a trailing-mark stem and a 4-code-point prefix (காப்பீடு/காப்பீட்டு, कांदा/कांद्यावर);
  - each token is hashed with blake2b to a uint32 index;
  - passages are BM25-saturated (k1 = 1.2, b = 0.75); Qdrant applies IDF.
  - `SPARSE_MODEL=Qdrant/bm25` (or SPLADE) can be swapped in when cached.
  - fastembed has no bge-m3 sparse head, so "bge-m3 sparse" was not available.
- **Search.** `query_points` prefetches the top `HYBRID_PREFETCH` (20) hits from each channel with the same payload filter (so superseded chunks never enter fusion) and fuses them with `Fusion.RRF`.
  - The reranker, when present, re-scores the top `RERANK_CANDIDATES` (15) before results are cut to top_k.
  - `search_in_document` stays dense-only with glossary-only expansion, so agent policy attachment is unchanged.
- **Reranker.** `get_reranker()` wraps fastembed `TextCrossEncoder`. It returns `None` (bypass) when:
  - `CI=true` or `KISANVAANI_OFFLINE`;
  - `USE_RERANKER=false`;
  - the weights are not cached and `RERANK_DOWNLOAD` is false;
  - the model fails to load.
  - A runtime rerank error keeps the RRF order.
- **Intent cues (`QUERY_CUES`).** spray_safety, tank_mix, cold_storage, money_debit, input_order, fertiliser and credit_loan.
  - Each lists terms in en, Hinglish, hi, mr, te and ta and appends the matching canonical English policy vocabulary.
  - spray_safety is suppressed when the question names a pest or disease (that question wants the crop guide).
  - tank_mix also fires when two chemicals are named under any alias.
  - cold_storage is skipped for storage-loss and sell-vs-store wording.
- **Sparse query = known vocabulary only.** It contains Latin-script words, matched glossary terms, canonical chemical names and the expansion. Free native-script words go to the dense model only (see 006.4 #2).

### 006.3 Results (top_k = 5; e5-large dense, reranker off because the weights are not cached)
| Set | Run | R@1 | R@3 | R@5 | MRR@5 | mean / p95 ms |
| --- | --- | --- | --- | --- | --- | --- |
| CSV, 39 RAG rows | baseline (dense e5) | 0.769 | 0.846 | 0.897 | 0.812 | 147 / 247 |
| CSV, 39 RAG rows | hybrid + cues | **0.897** | **1.000** | **1.000** | **0.940** | 231 / 406 |
| golden, 25 | baseline (dense e5) | 0.980 | 0.980 | 0.980 | 1.000 | 192 / 256 |
| golden, 25 | hybrid + cues | 0.980 | **1.000** | **1.000** | 1.000 | 266 / 378 |

- All six targeted CSV misses are fixed: Q014, Q041, Q048, Q069 and Q075 now rank 1, and Q046 ranks 2.
- No CSV query has recall@3 = 0.
- On the golden set, hg-08 (tank mix → cotton guide) is now found. Golden chunk-level recall@5 went from 0.98 to 1.00, and chunk MRR from 0.98 to 0.96.
- Rank-1 losses remain on Q040, where the spray cue puts the safety policy above the soybean guide (arguably right: it is a "can I spray tomorrow" question), and on Q029 and Q074.
- Latency rose by about 80 ms mean, from the second channel, cue detection and the chemical-alias scan.
- pytest: 354 passed with `CI=true` and locally (41 new in `tests/test_hybrid_retrieval.py`).

### 006.4 Where the AI was wrong, and the fix
| # | Issue | Fix |
| --- | --- | --- |
| 1 | The tokenizer's stem-only rule did not join Tamil காப்பீடு and காப்பீட்டு (consonant doubling) | Added the 4-code-point prefix term |
| 2 | The first hybrid run cut golden-set Hindi R@1 from 1.00 to 0.56: with one Hindi and one Marathi document, IDF made any Devanagari word pull the soybean or onion guide | Indic stopwords added; the sparse query now uses only known vocabulary |
| 3 | Q024 (moneylender loan) retrieved the Marathi onion guide, which genuinely contains हप्ता/कर्ज | Added the credit_loan cue |
| 4 | The cold_storage cue overrode storage-practice questions (hi-09 weight loss, Q047 sell-vs-store) | Added cue `skip_terms` |

### 006.5 Caveats
- **The cues were partly designed from the CSV failures.** The golden set is the held-out check, and it is near its ceiling. A third, unseen set would be needed to claim generalisation.
- ~~**Neither dense bge-m3 nor the reranker was measured on this machine**~~ **Updated in 007:** `bge-m3` dense (`0.897 R@1 / 0.923 R@3`) and `bge-m3` hybrid RRF (`0.923 R@1 / 1.000 R@3 / 0.957 MRR@5`) were both measured in Docker; the full FP32 cross-encoder thrashed CPU/RAM on a 7.31 GB VM and was bypassed in favour of `USE_RERANKER=false`.
- **`csv_hybrid_rerank` / `golden_hybrid_rerank` keep the requested tag names, but the reranker was off.** The report's `index.reranker` field says `off`.

---

## 007 — Docker deployment troubleshooting and bge-m3 benchmarks (2026-12-07)

### 007.1 Goal
Run the hybrid retriever from 006 with the real **bge-m3** dense model. bge-m3 is not cached on my Windows host, so I used the Docker stack, where `EMBED_DOWNLOAD=true` downloads it into the `models` volume. I wanted bge-m3 dense and bge-m3 hybrid numbers on the 39-query CSV benchmark. I hit three deployment problems on the way. I diagnosed and fixed them myself; this entry records them.

### 007.2 What I did, in order
1. Rebuilt and started the stack: `docker compose up -d --build`. I confirmed every service was healthy with `docker compose ps`.
2. Ran the bge-m3 dense baseline inside `rag-service` with `--rebuild`, which builds a temporary embedded index in `/tmp` with `get_embedder()`, i.e. bge-m3. Report: `eval/results/retrieval_bge_m3_dense_baseline.json` (2026-12-07T15:43Z).
3. Ran the hybrid retriever with the reranker enabled. It thrashed (007.4 #2). I stopped it and re-ran it with `USE_RERANKER=false`. Report: `eval/results/retrieval_bge_m3_hybrid_only.json` (2026-12-07T17:54Z).
4. Copied both reports to the host and committed them in `3e78335`.

### 007.3 Results (39-query CSV, top_k = 5, both runs in the same container)
| Run | R@1 | R@3 | R@5 | MRR@5 | mean ms | p95 ms | Failures (R@3 = 0) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| bge-m3 dense | 0.897 | 0.923 | 0.949 | 0.915 | 225.5 | 444.6 | 3: Q041, Q046, Q075 |
| bge-m3 hybrid + cues, `USE_RERANKER=false` | **0.923** | **1.000** | **1.000** | **0.957** | 267.6 | 412.7 | **0** |

- p95 latency was **−31.9 ms** compared with dense, and mean latency +42.2 ms.
- All three bge-m3 dense failures are spray-safety and tank-mix questions. That confirms the intent-overlap problem is a corpus property, not an e5 weakness ([DATA_QUALITY.md R3](DATA_QUALITY.md)).
- Full per-language and per-domain tables are in [EVALUATION.md](EVALUATION.md).

### 007.4 Problems, diagnosis and fix
| # | Symptom | Diagnosis | Fix |
| --- | --- | --- | --- |
| 1 | Running the updated `eval/eval_retrieval.py` against `rag-service` failed with `AttributeError: 'KnowledgeStore' object has no attribute 'describe'` | **Stale image.** The eval script came from my updated host checkout, but `src/knowledge_store.py` inside the container was the pre-hybrid version baked into the old image. `docker-compose.yml` bind-mounts no source code: the Dockerfile `COPY`s `src/`, `scripts/` and `eval/` at build time, so a running container never sees host code changes | `docker compose build rag-service`, then `docker compose up -d rag-service`. Re-checked `/health`, which now reports `search_mode`, `sparse`, `fusion` and `reranker`. Rule I now follow: rebuild after every code change before testing in a container (documented in Readme §2) |
| 2 | The hybrid run with the reranker ran for **44 min** at **699.8 % CPU** and **6.38 / 7.31 GB RAM** without finishing | **CPU/RAM thrashing.** bge-m3 (~2.3 GB) and the full FP32 `BAAI/bge-reranker-v2-m3` (2.27 GB) were loaded together in one CPU-only container on a 7.31 GB Docker VM, and the reranker scores 15 query–passage pairs per query | Stopped the run. Benchmarked bge-m3 hybrid RRF with `USE_RERANKER=false` (007.3): it already reaches Recall@3 = 1.000 with no failures, so the reranker is not needed to meet the quality bar on this corpus. Set `USE_RERANKER=false` in `.env.example` for constrained hosts. Documented `RERANKER_MODEL=BAAI/bge-reranker-v2-m3-int8` (0.57 GB, in fastembed's `TextCrossEncoder` list) as the next thing to try |
| 3 | `docker compose run ...` left stray `kisanvaani-...-run-<id>` containers outside the project's service group in Docker Desktop. A health check from Windows against `localhost:8001` failed | **Container lifecycle and networking.** `run` creates a new one-off container each time (and keeps it unless `--rm` is passed). `rag-service` only `expose`s 8001 on the compose network; only the gateway's 8000 is published to the host | Switched to `docker compose exec rag-service ...`, which runs in the existing service container with its network, `.env` and `models` volume. I checked health and search from inside the container with Python `urllib` against `http://localhost:8001/health` (no curl in the image). Commands are in Readme §2 |

No AI-written code was wrong here. Problems 1–3 were environment and operations issues. Problem 1 did show that the 006 change (a new `describe()` method used by the eval script) needs an image rebuild to reach a running stack.

### 007.5 What I (developer) reviewed and how
- [x] Confirmed `/health` on `rag-service` from inside the container after the rebuild: hybrid mode, `token-hash-bm25` sparse encoder, reranker off (`points: 32`).
- [x] Verified live Qdrant collection schema (`dense` + `sparse` named vectors) and tested end-to-end `/search` on `"उद्या कांद्यावर फवारणी करू का?"` (`KB-COOP-SAFE-EN` rank 1, `KB-CROP-ONI-MR` rank 3).
- [x] Query-level check of the two saved bge-m3 reports (done with Claude Code while writing this entry): the hybrid run finds the three dense failures (Q041, Q046, Q075) at ranks 1, 2 and 2. Its remaining R@1 misses are Q040 (rank 3), Q046 (rank 2) and Q075 (rank 2).
- [x] `CI=true python -m pytest -q` after the documentation update: 354 passed.

### 007.6 Open items carried forward
- **Benchmark `BAAI/bge-reranker-v2-m3-int8`** in Docker (`RERANK_DOWNLOAD=true USE_RERANKER=true`), or the full model on a host with more RAM, and record it with a new `--tag`.
- **Run bge-m3 on the golden set too.** Only e5 runs exist for it.
- **Optional dev convenience:** a `docker-compose.override.yml` that bind-mounts `src/` and `eval/` would remove the rebuild step during development. The production image should keep copying the code.
- `.env.example` currently contains the "3b" retrieval block twice (lines 39–51 with `USE_RERANKER=true`, lines 79–85 with `USE_RERANKER=false`). Keep one block, with `false` as the default.

---

## 008 — Frontend session isolation on user switch (2026-12-08)

### 008.1 Prompt / goal
I was testing role switching in the web app (`http://localhost:8000`). When I switched from a farmer (`F0002`) to a field officer (`S001`) or an expert (`S101`) with the **Use** button, the previous user's chat messages stayed on screen. The new session should have started empty. My goal was to give every user switch a clean session, without changing the identity headers or any RBAC behaviour.

### 008.2 What was changed (`frontend/app.js` only, +41 / −5)
- **Session counter.** I added `state.session`, a counter that only ever increases. It is bumped every time **Use** signs in with a different `farmer_id` / `staff_id` than the current one. Changing only the role or district with the same ID, and the automatic sign-in on page load, do not bump it.
- **`resetSession()`**, called from `signIn()` when the ID changes. It:
  - bumps the counter and sets `state.me = null`;
  - stops any recording in progress;
  - clears the chat transcript (`#messages`), the question box and any pending photo or recording (`clearAttachment()`);
  - clears the expert-queue list and its count badge;
  - switches back to the **Ask** tab (`showTab("chat")`).
- **Guards on async callbacks.** Each async operation records the session it started in, and drops its result if the session has changed since. This covers:
  - `send()`: the `/chat`, `/voice` and `/vision` answers, and their error messages;
  - `refreshQueue()`: the `/escalations` list;
  - `signIn()`: the `/me` response, if the user switched again while it was in flight;
  - the `MediaRecorder` `onstop` handler: a recording made by the previous user is discarded.
- **What did not change:** `headers()` (`X-User-Id` / `X-User-Role` / `X-User-District`), `api()`, the `localStorage` keys (`kv.user`, `kv.district`, `kv.role`) and all gateway code. RBAC behaviour is identical. On purpose, I did not keep per-user chat history in `sessionStorage`: on a shared phone, the next person could read the previous farmer's loans and balances from it.

### 008.3 Root cause & verification
- **The data was always isolated on the server.** `load_auth_context` and `SecureRepository` check the `X-User-Id` header against the DB on every request. After a switch, every *new* request was answered for the new user only.
- **The leak was purely client-side.** `frontend/app.js` kept one shared DOM transcript (`<ol id="messages">`) for the whole page, and nothing cleared it when the identity changed. The previous farmer's answers therefore stayed visible to whoever used the phone next.
- **Async results were never invalidated.** A slow `/chat` or `/voice` answer started by the previous user would still be appended after the switch, which is a race between the switch and in-flight requests.
- **The rebuild requirement is the same lesson as 007.4 #1.** The gateway serves `frontend/` from the files copied into the image (`StaticFiles(directory=FRONTEND_DIR)`; nothing is bind-mounted). So the container kept serving the old `app.js` until I rebuilt it, and the browser also cached the old file.
- `CI=true python -m pytest -q tests/test_api.py` passed (14 tests, including `test_frontend_is_served`).

### 008.4 Problems, diagnosis and fix
| # | Symptom (manual UI testing) | Diagnosis | Fix |
| --- | --- | --- | --- |
| 1 | Chat bubbles persisted across user switches (`F0002` → `S001` / `S101`) | One shared, never-cleared DOM transcript in `frontend/app.js`. The server-side RBAC was correct | `resetSession()` clears the transcript, input, attachments and queue, and resets to the Ask tab, whenever **Use** switches to a different user ID |
| 2 | Risk of a slow in-flight request from the previous user rendering into the new user's chat. After the fix, the browser kept showing the old behaviour | The async callbacks had no notion of which user started them. The gateway image and the browser cache both still held the old `app.js` | `state.session` checks in every async callback. I rebuilt the gateway with `docker compose build --no-cache gateway` and verified with a hard browser reload (`Ctrl + Shift + R`) |

### 008.5 What I (developer) reviewed and how
- Inspected `git diff frontend/app.js` and confirmed that `headers()`, `api()` and the gateway were untouched.
- Rebuilt and restarted the gateway without cache: `docker compose build --no-cache gateway && docker compose up -d gateway`. Then I hard-refreshed the browser (`Ctrl + Shift + R`).
- Verified clean session isolation by switching between `F0002` (farmer), `S001` (field officer) and `S101` (expert). Each switch starts on the Ask tab with an empty chat, and the expert queue reloads for the new user.

### 008.6 Open items carried forward
- **ID placeholder.** The staff placeholder reads "Staff ID e.g. S001" for both Field Officer and Expert. Show `S001` for Field Officer and `S101` for Expert.
- **Blob URL clean-up.** Object URLs created for photo and recording previews are not revoked when a session is reset (a small memory leak in long sessions). Call `URL.revokeObjectURL` in `resetSession()`.
- **Cache busting.** Serve `app.js` with a content hash or `Cache-Control: no-cache`, so a rebuilt gateway is picked up without a hard reload.
- **No automated browser test.** The UI behaviour is verified manually only. A Playwright test for "switch user → empty chat" would guard against regressions.
