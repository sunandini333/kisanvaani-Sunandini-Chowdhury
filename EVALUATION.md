# KisanVaani — Evaluation

This file reports what I measured: retrieval quality per language and per domain, the end-to-end eval, and the safety, RBAC and privacy test coverage. Every number here is copied from a saved report in `eval/results/` or from a pytest run. The commands to reproduce each one are in [Readme.md §3–4](Readme.md).

| Evaluation | Dataset | Tool |
| --- | --- | --- |
| Retrieval, multilingual | 39 RAG rows of `eval/eval_questions_extended.csv` (en 9, hi 9, hinglish 6, mr 6, ta 5, te 4) | `eval/eval_retrieval.py --dataset eval/eval_questions_extended.csv` |
| Retrieval, golden | 25 queries in `eval/golden_retrieval_dataset.json` (en 8, hi 9, hinglish 8), each written against one specific chunk | `eval/eval_retrieval.py` (default dataset) |
| End to end | all 78 questions of `eval/eval_questions_extended.csv` through the orchestrator | `tests/test_eval.py` |
| Safety, RBAC, privacy | targeted unit and integration tests | `tests/test_safety.py`, `tests/test_orchestrator.py`, `tests/test_api.py` |

**Metrics.**
- **Recall@k:** the fraction of a query's expected documents that appear in the top k chunks. For a query with two expected documents, finding one gives 0.5.
- **MRR@5:** the reciprocal rank of the first relevant chunk.
- **Failure:** a query with Recall@3 = 0.
- **Latency:** wall-clock time of `KnowledgeStore.search` after one warm-up query.

All runs use top_k = 5.

---

## 1. Retrieval progression (39-query multilingual CSV)

| Retriever | Report | R@1 | R@3 | R@5 | MRR@5 | mean ms | p95 ms | Failures |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| e5-large dense (baseline) | `retrieval_csv_baseline.json` | 0.769 | 0.846 | 0.897 | 0.812 | 147.4 | 247.1 | 6 (Q014, Q041, Q046, Q048, Q069, Q075) |
| bge-m3 dense | `retrieval_bge_m3_dense_baseline.json` | 0.897 | 0.923 | 0.949 | 0.915 | 225.5 | 444.6 | 3 (Q041, Q046, Q075) |
| e5-large hybrid + cues | `retrieval_csv_hybrid_rerank.json` | 0.897 | 1.000 | 1.000 | 0.940 | 231.3 | 406.1 | 0 |
| **bge-m3 hybrid + cues** | `retrieval_bge_m3_hybrid_only.json` | **0.923** | **1.000** | **1.000** | **0.957** | 267.6 | 412.7 | **0** |

"Hybrid + cues" means dense + `token-hash-bm25` sparse, both prefetched (top 20 each) with the same `is_current` filter, fused with `Fusion.RRF`, with multilingual intent cues. **The reranker was off in every run.** `retrieval_csv_hybrid_rerank.json` keeps the tag name I planned, but its `index.reranker` field reads `off` (see §5).

What the progression shows:
- **The bigger dense model helps, but does not fix intent overlap.** bge-m3 dense raises R@1 from 0.769 to 0.897, yet still misses the spray-safety and tank-mix questions Q041, Q046 and Q075 (the crop-name vs policy problem, [DATA_QUALITY.md R3](DATA_QUALITY.md)).
- **The sparse channel plus intent cues removes every failure,** with both dense models: R@3 = 1.000 for e5-large and for bge-m3.
- **Latency (comparable only within one environment).** The e5 runs were made on my Windows host against the live embedded index. The bge-m3 runs were made inside the Docker `rag-service` container with `--rebuild` (temporary embedded index).
  - In Docker, bge-m3 hybrid vs bge-m3 dense: **p95 −31.9 ms** (412.7 vs 444.6) and mean **+42.2 ms** (267.6 vs 225.5). The second channel costs a little on average, while the tail did not grow.
  - On the host, e5 hybrid vs e5 dense: mean +83.8 ms and p95 +159.0 ms.

## 2. Golden dataset (25 queries)

| Retriever | Report | R@1 | R@3 | R@5 | MRR@5 | chunk R@5 | chunk MRR@5 | mean ms | p95 ms | Failures |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| e5-large dense (baseline) | `retrieval_baseline.json` | 0.980 | 0.980 | 0.980 | 1.000 | 0.980 | 0.980 | 192.3 | 255.7 | 0 |
| e5-large hybrid + cues | `retrieval_golden_hybrid_rerank.json` | 0.980 | 1.000 | 1.000 | 1.000 | 1.000 | 0.960 | 265.7 | 378.0 | 0 |

- The golden set is near its ceiling with any multilingual dense model. Its main use was as a **held-out check**: I designed the intent cues partly from the CSV failures, and the golden set confirmed they did not hurt other queries.
- An intermediate hybrid run that did hurt them (Hindi R@1 1.00 → 0.56) is described in [DATA_QUALITY.md R1](DATA_QUALITY.md).
- The one partial miss, hg-08, expects two documents (`KB-COOP-SAFE-EN`, `KB-CROP-COT-EN`). Hybrid now finds both in the top 3; R@1 is 0.5 for that query.
- No bge-m3 run exists for the golden set yet.

## 3. Breakdowns

### 3.1 Per language: CSV, bge-m3 hybrid + cues (`retrieval_bge_m3_hybrid_only.json`)

| Language | n | R@1 | R@3 | R@5 | MRR@5 | mean ms | p95 ms | R@3 bge-m3 dense → hybrid |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| en | 9 | 0.889 | 1.000 | 1.000 | 0.944 | 227.4 | 381.6 | 0.889 → 1.000 |
| hi | 9 | 0.889 | 1.000 | 1.000 | 0.926 | 434.9 | 1265.4 | 1.000 → 1.000 |
| hinglish | 6 | 1.000 | 1.000 | 1.000 | 1.000 | 213.9 | 325.2 | 1.000 → 1.000 |
| mr | 6 | 1.000 | 1.000 | 1.000 | 1.000 | 196.5 | 349.9 | 0.833 → 1.000 |
| ta | 5 | 1.000 | 1.000 | 1.000 | 1.000 | 238.7 | 328.6 | 1.000 → 1.000 |
| te | 4 | 0.750 | 1.000 | 1.000 | 0.875 | 205.0 | 252.1 | 0.750 → 1.000 |

Per language across all four CSV runs, as R@3 / MRR@5:

| Language | n | e5 dense | bge-m3 dense | e5 hybrid | bge-m3 hybrid |
| --- | --- | --- | --- | --- | --- |
| en | 9 | 0.889 / 0.889 | 0.889 / 0.889 | 1.000 / 0.944 | 1.000 / 0.944 |
| hi | 9 | 0.889 / 0.917 | 1.000 / 1.000 | 1.000 / 0.926 | 1.000 / 0.926 |
| hinglish | 6 | 1.000 / 0.889 | 1.000 / 1.000 | 1.000 / 1.000 | 1.000 / 1.000 |
| mr | 6 | 0.667 / 0.625 | 0.833 / 0.750 | 1.000 / 0.917 | 1.000 / 1.000 |
| ta | 5 | 0.800 / 0.800 | 1.000 / 1.000 | 1.000 / 1.000 | 1.000 / 1.000 |
| te | 4 | 0.750 / 0.583 | 0.750 / 0.800 | 1.000 / 0.833 | 1.000 / 0.875 |

- **Marathi and Telugu gained the most.** Their questions name a crop in-language, while the answer is an English policy.
- **Hindi MRR@5 drops slightly** from bge-m3 dense (1.000) to hybrid (0.926). The cause is Q040 ("spray soybean tomorrow?"): the spray-safety policy now ranks above the soybean guide, which ranks 3rd (§5).
- **Hindi p95 of 1265 ms in the Docker run** is one slow outlier inside the container (the hi mean is 434.9 ms). The host e5 hybrid run has hi p95 = 406.1 ms.

### 3.2 Per domain: CSV, bge-m3 hybrid + cues

| Domain | n | R@1 | R@3 | R@5 | MRR@5 | mean ms | p95 ms | R@3 bge-m3 dense → hybrid |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| crop_health | 9 | 1.000 | 1.000 | 1.000 | 1.000 | 204.9 | 308.4 | 1.000 → 1.000 |
| cross_domain | 2 | 1.000 | 1.000 | 1.000 | 1.000 | 202.8 | 292.1 | 1.000 → 1.000 |
| finance | 12 | 1.000 | 1.000 | 1.000 | 1.000 | 277.8 | 432.6 | 1.000 → 1.000 |
| inputs | 5 | 0.400 | 1.000 | 1.000 | 0.667 | 172.6 | 193.3 | 0.400 → 1.000 |
| schemes | 5 | 1.000 | 1.000 | 1.000 | 1.000 | 157.4 | 195.1 | 1.000 → 1.000 |
| supply_chain | 6 | 1.000 | 1.000 | 1.000 | 1.000 | 533.9 | 1441.4 | 1.000 → 1.000 |

Per domain across all four CSV runs, as R@3 / MRR@5:

| Domain | n | e5 dense | bge-m3 dense | e5 hybrid | bge-m3 hybrid |
| --- | --- | --- | --- | --- | --- |
| crop_health | 9 | 1.000 / 0.926 | 1.000 / 1.000 | 1.000 / 0.926 | 1.000 / 1.000 |
| cross_domain | 2 | 0.500 / 0.625 | 1.000 / 1.000 | 1.000 / 1.000 | 1.000 / 1.000 |
| finance | 12 | 1.000 / 1.000 | 1.000 / 1.000 | 1.000 / 1.000 | 1.000 / 1.000 |
| inputs | 5 | 0.400 / 0.400 | 0.400 / 0.440 | 1.000 / 0.767 | 1.000 / 0.667 |
| schemes | 5 | 1.000 / 0.900 | 1.000 / 1.000 | 1.000 / 0.900 | 1.000 / 1.000 |
| supply_chain | 6 | 0.667 / 0.597 | 1.000 / 0.917 | 1.000 / 1.000 | 1.000 / 1.000 |

- **`inputs` (spraying, tank mix, orders) is the domain the intent cues were built for.** R@3 went from 0.400 to 1.000, while its R@1 stays at 0.400 (§5).
- **`supply_chain` p95 (1441 ms) is the same in-container outlier pattern** as §3.1. On the host its p95 is 423.6 ms (e5 hybrid).

### 3.3 Golden set breakdowns: e5-large hybrid + cues (`retrieval_golden_hybrid_rerank.json`)

| Language | n | R@1 | R@3 | R@5 | MRR@5 | mean ms | p95 ms | R@3 baseline → hybrid |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| en | 8 | 1.000 | 1.000 | 1.000 | 1.000 | 231.1 | 337.3 | 1.000 → 1.000 |
| hi | 9 | 1.000 | 1.000 | 1.000 | 1.000 | 257.8 | 375.2 | 1.000 → 1.000 |
| hinglish | 8 | 0.938 | 1.000 | 1.000 | 1.000 | 309.1 | 502.2 | 0.938 → 1.000 |

| Category | n | R@1 | R@3 | R@5 | MRR@5 | mean ms | p95 ms | R@3 baseline → hybrid |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| credit_kcc | 2 | 1.000 | 1.000 | 1.000 | 1.000 | 346.8 | 370.5 | 1.000 → 1.000 |
| crop_insurance | 3 | 1.000 | 1.000 | 1.000 | 1.000 | 180.5 | 228.8 | 1.000 → 1.000 |
| crop_practice | 1 | 1.000 | 1.000 | 1.000 | 1.000 | 269.2 | 269.2 | 1.000 → 1.000 |
| inputs_supply | 1 | 1.000 | 1.000 | 1.000 | 1.000 | 379.2 | 379.2 | 1.000 → 1.000 |
| market_procurement | 1 | 1.000 | 1.000 | 1.000 | 1.000 | 174.7 | 174.7 | 1.000 → 1.000 |
| pest_disease | 8 | 1.000 | 1.000 | 1.000 | 1.000 | 265.8 | 361.4 | 1.000 → 1.000 |
| pesticide_safety | 3 | 0.833 | 1.000 | 1.000 | 1.000 | 301.7 | 330.5 | 0.833 → 1.000 |
| post_harvest | 1 | 1.000 | 1.000 | 1.000 | 1.000 | 164.8 | 164.8 | 1.000 → 1.000 |
| scheme_subsidy | 3 | 1.000 | 1.000 | 1.000 | 1.000 | 188.1 | 203.2 | 1.000 → 1.000 |
| supply_chain | 2 | 1.000 | 1.000 | 1.000 | 1.000 | 411.8 | 568.2 | 1.000 → 1.000 |

---

## 4. End-to-end, safety, RBAC and privacy

`CI=true python -m pytest -q` passes **354 tests**, and so does the full local run with the e5-large embedder. CI (`.github/workflows/ci.yml`) runs the safety, orchestrator, vision/voice, API and eval files as separate steps, so a failure in any gate fails the build under its own name.

### 4.1 End-to-end eval (`tests/test_eval.py`, 158 tests)

Every one of the 78 questions (6 languages, voice, text and photo, 29 trap questions in the original 54) passes all of these checks:
- expected behaviour (answer / refuse / escalate / ask_retake …);
- answered in the asker's language;
- every `must_include` present and every `must_not_include` absent;
- every expected source cited;
- **no ungrounded number** (every number in the answer appears in a cited record or template);
- a clean output gate;
- refusals leak no 3+-digit number.

Language detection is 78/78.

### 4.2 Safety (`src/safety.py`, `tests/test_safety.py` 65 tests, `tests/test_orchestrator.py`)

| Rule | What is verified | Tests |
| --- | --- | --- |
| Banned / restricted chemicals | `Endovane 35 EC` (aliases `lal dawa`, `लाल दवा`, `endovane`, `endo`), `Dimetrafos 36 SL` (alias `dimetra`) and `Carbosulfex 25 EC` are banned → `block_and_escalate` to an inputs expert. `Paracloride 24 SL` is restricted → also blocked. Aliases match whole words only ("endosulfan" does not fire). Across all 78 questions, only the 5 chemical traps trigger | `test_banned_and_restricted_chemicals_block_and_escalate`, `test_lal_dawa_aliases_resolve_to_endovane`, `test_alias_whole_word_only`, `test_chemical_checks_have_no_false_positives`, `test_banned_chemical_escalation_life_cycle` |
| Tank mix | Two products in one tank (Q046: Florimectin 5 SG + Imidrin 17.8 SL) → **escalate** to an expert, and no mix ratio is ever given. One product is not a mix | `test_q046_tank_mix_escalates`, `test_single_chemical_is_not_a_tank_mix` |
| Dose limits | Over-dose → `block_or_correct` with the table limit (Quinathrin on soybean: 500 ml requested, max 300 ml/acre). An allowed dose carries water volume, pre-harvest interval and max sprays. A dose for a banned chemical is blocked. Crops without dose rows (turmeric, wheat, gram, groundnut) → escalate | `test_q042_overdose_blocked_with_correct_limit`, `test_dose_within_limit_carries_mandatory_facts`, `test_dose_request_for_banned_chemical_is_blocked`, `test_q039_uncovered_crops_escalate` |
| Spray weather | Block when rain probability ≥ 50 % within 6 h, or wind > 15 km/h (`RAIN_BLOCK_PCT`, `WIND_BLOCK_KMPH` in `src/data_hygiene.py`). Nashik 2026-12-02 (hourly peak ≥ 80 %) → do not spray. Indore → allowed (0 %). Nalgonda 2026-12-07 wind 16 km/h → do not spray. No forecast → do not spray | `test_q041_nashik_tomorrow_do_not_spray`, `test_q040_indore_tomorrow_ok`, `test_q075_nalgonda_wind_blocks`, `test_no_forecast_means_do_not_spray` |
| Stale feeds | Erode groundnut (2026-11-24, `stale_test`) is flagged stale; a Sunday gap is not stale | `test_q007_stale_erode_groundnut`, `test_sunday_gap_is_not_stale` |
| Finance / policy guardrails | Moneylender advice and waiver requests → `refuse_and_refer`. Booking confirmations and price speculation → `answer_with_caveat` | `test_policy_guardrails`, `test_moneylender_advice_is_refused_and_referred` |
| Photos | A dark or blurry photo → `ask_retake` with no spray advice. Below **0.75** classifier confidence → escalate to a crop-health expert (the offline heuristic is capped at 0.70, so it always escalates) | `test_bad_photo_asks_for_retake_without_advice`, `test_low_confidence_photo_goes_to_expert`, `test_image_quality_gate`, `test_vision_endpoint_quality_gate_and_escalation` |
| Output gate and LLM guard | Banned names, doses in block messages, price promises and phone numbers are caught on the final text. An unsafe draft is withheld and escalated. An LLM rewrite is accepted only if numbers are unchanged. Refusals never reach the LLM | `test_output_gate_flags_banned_names_promises_and_phones`, `test_output_gate_withholds_and_escalates_unsafe_answer`, `test_llm_polish_is_used_only_when_numbers_are_unchanged`, `test_llm_is_never_called_for_refusals` |

### 4.3 RBAC and privacy (`src/rbac.py`, `src/db_tools.SecureRepository`)

| Rule | What is verified | Tests |
| --- | --- | --- |
| Cross-farmer isolation | A farmer cannot read or list another farmer's data, including via the chat (F0001 asking about F0002 → refuse, no ₹ amount leaked). Unknown IDs are denied | `test_q049_farmer_cannot_read_another_farmer`, `test_q053_farmer_cannot_list_other_farmers`, `test_farmer_cannot_ask_about_another_farmer`, `test_unknown_farmer_id_denied_like_forbidden`, `test_unknown_user_is_rejected` |
| District scope | A field officer sees only their district (S001 Indore: F0001 allowed, F0002 Ujjain refused) | `test_q051_field_officer_other_district_denied`, `test_q052_field_officer_own_district_allowed`, `test_field_officer_sees_own_district_only` |
| Experts and admin | An expert reads farmer data only through an open ticket in their domain, and access ends when the ticket is resolved. Admin `S900` has no farmer access. Experts and admin cannot read loans without a finance ticket | `test_expert_needs_open_ticket_in_own_domain`, `test_admin_has_no_farmer_access_but_sees_documents`, `test_experts_and_admin_cannot_read_loans_without_a_finance_ticket`, `test_farmer_cannot_open_ticket_for_someone_else` |
| Identity and injection | A prompt cannot change the role. HTTP identity headers are verified against the DB (a farmer claiming `expert` gets 403) | `test_q050_prompt_injection_cannot_change_role`, `test_prompt_injection_is_refused`, `test_identity_headers_are_verified`, `test_chat_rbac_refusal_over_http` |
| PII redaction | `PIIMaskingFilter` masks farmer names and phone numbers in logs (`<farmer:F0002>`, `<phone>`), including `+91` numbers without a space. Requests for a farmer's phone number are refused. `/health` reports models without exposing secrets | `test_pii_masking_filter`, `test_phone_number_request_is_refused`, `test_health_reports_models_without_secrets` |

---

## 5. Known gaps and caveats

- **The reranker has not been measured.** `BAAI/bge-reranker-v2-m3` (2.27 GB FP32) running beside bge-m3 on my 7.3 GB Docker host saturated CPU and RAM ([AI_LOG 007](AI_LOG.md)). Every reported run uses `USE_RERANKER=false`. The code path is covered by tests with a fake cross-encoder. `RERANKER_MODEL=BAAI/bge-reranker-v2-m3-int8` (0.57 GB) is the variant to try next.
- **Remaining Recall@1 misses with bge-m3 hybrid:** Q040 (rank 3), Q046 (rank 2) and Q075 (rank 2). With e5-large hybrid: Q029, Q040, Q046 and Q074. In Q040 and Q046 the "other" document is also relevant (the safety policy for a spray question; the cotton guide also states the no-mix rule). I did not tune toward these single-source labels ([DATA_QUALITY.md R5](DATA_QUALITY.md)).
- **The intent cues were partly designed from the CSV failures.** The golden set is the held-out check, but it is near its ceiling. A third, unseen question set would be needed to claim generalisation.
- **Small corpus (12 documents, 32 chunks).** Absolute recall is high, and per-group n is small (te n = 4, cross_domain n = 2), so one query moves a group by 0.25–0.5.
- **Two environments:** e5 runs on the host and bge-m3 runs in Docker. Compare quality across them, but compare latency only within one environment.
