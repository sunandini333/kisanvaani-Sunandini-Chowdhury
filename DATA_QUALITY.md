# Data Quality Report — KisanVaani data pack

This report lists every problem found in `kisanvaani-data-pack/` and how the system handles it.

## 1. Method

| Item | Value |
| --- | --- |
| Reference clock ("now") | `2026-12-01T21:30:00+05:30`, Tuesday. Today = 2026-12-01, tomorrow = 2026-12-02 |
| Where the clock lives | `src/data_hygiene.get_now()`: reads `APP_FIXED_NOW` and defaults to the value above. No code calls `datetime.now()` |
| Audit script | `scripts/audit_data_pack.py`, read-only and deterministic (two runs give identical output) |
| Shared rules | `src/data_hygiene.py`, used by the audit, and later by ingestion and the agent tools |
| Evidence | `reports/audit_report.json` (every finding, with IDs) and `reports/audit_console.txt` (console output) |
| Result | **109 checks: 11 ISSUE, 32 WARN, 66 OK** |

**Severity levels.** **ISSUE** means the data is wrong or contradicts itself. **WARN** means the data is valid but needs special handling, such as a conditional null, a gap, OCR or a stale value. **OK** means the check passed and is recorded as verified.

**Principles behind every fix below**
1. **Flag, don't delete.** Loaders keep every row and add boolean flags such as `is_future_delivery_anomaly` and `is_delayed_order`. Nothing is dropped or "corrected" silently.
2. **Compute time-dependent values at query time** from `get_now()`. Stored fields such as `days_overdue` are never trusted for this.
3. **Numbers come from tables and feeds only.** When a record is suspect, the assistant says so, gives the record's date and offers escalation. It never fills a gap with a guess.
4. **Fail safe.** Missing weather means "don't advise spraying". An unclear photo means "retake". An uncovered crop means "escalate".

In the **Where** column, items marked *Phase 2* describe planned ingestion or agent behaviour that is not built yet. Every other item is already implemented in `src/data_hygiene.py`.

**Status update (2026-12-07).** Sections 1–6 are my original Phase 1 audit record, and I have kept them unchanged. Since then I built the *Phase 2* items in Phases 2 and 3:
- ingestion into SQL with the hygiene flags persisted;
- Tesseract OCR of the scanned circular;
- the `order_ledger_reconciliation` view;
- RBAC and PII masking;
- the safety service;
- the 7-agent router.

The tests that cover them are listed in [EVALUATION.md §4](EVALUATION.md). Section 7 is new. It records the data problems I found in the **knowledge base itself** while evaluating retrieval, and how the retriever handles them.

---

## 2. Structured tables (`structured/*.csv`)

All 17 CSVs load as UTF-8. Row counts: chemicals 9, cold_storage 8, depot_inventory 120, depots 8, dose_limits 12, farmers 40, glossary 32, insurance_claims 13, ledger 239, loans 32, mandi_prices 364, msp_procurement 6, orders 80, schemes 3, staff 13, storage_bookings 2, subsidy_applications 2.

### 2.1 Issues

| # | Finding (audit check) | Evidence | Ingestion | Runtime | Where |
| --- | --- | --- | --- | --- | --- |
| S1 | **staff.csv has 13 rows; README says 14** (`row_count_vs_readme`) | 8 field officers, 4 experts, 1 admin. The data does not show which row is missing | Load the 13 rows as they are. Do not invent a staff record | An unknown staff ID is denied by the gateway. All 8 districts have a field officer, and all 6 answerable domains have an expert | Phase 2 (auth) |
| S2 | **Orders marked `delivered` with a future `delivered_on`** (`orders_future_delivery`) | 4 orders: O00012 (2026-12-04), O00046 (2026-12-02), O00061 (2026-12-03), O00065 (2026-12-02) | Keep the rows. Set `is_future_delivery_anomaly=True` | Never say "delivered on <future date>". Say: "The record shows delivery on X, which is after today, so I can't confirm it was delivered. I've flagged it to your field officer." | `flag_orders()` |
| S3 | **Active orders past `expected_delivery`** (`orders_delayed_active`) | 30 orders (placed 12, packed 9, dispatched 9), 1 to 30 days late: O00003, O00004, O00005, O00010, O00015, O00016, O00019, O00020, O00021, O00022, O00024, O00025, O00029, O00031, O00033, O00037, O00038, O00041, O00044, O00047, O00049, O00050, O00057, O00062, O00067, O00069, O00073, O00074, O00075, O00077 | `is_delayed_order=True`, plus `days_late` computed from the clock | Give the status, the expected date and "N days late". Offer a complaint to the field officer, who must reply within 3 working days (input_ordering_policy.docx §6) | `flag_orders()` |
| S4 | **No `delay_reason` on any delayed order** (`orders_delay_reason_missing`) | All 30 delayed orders above have an empty reason. The only reason in the file is on O90001 ("Out of stock at depot; restock expected 2026-12-06"), and that order is not late (expected 2026-12-08) | `is_missing_delay_reason=True` | Never invent a reason. Say "no reason is recorded" and escalate | `flag_orders()` |
| S5 | **Member-credit orders without a ledger debit** (`member_credit_reconciliation`) | 25 non-cancelled `member_credit` orders. Only 1 links to the ledger (O90001 ↔ T00004 by `reference`). No match by farmer and amount for the others. **24 have no debit**: O00001, O00007, O00011, O00012, O00014, O00016, O00017, O00022, O00024, O00026, O00027, O00037, O00038, O00039, O00041, O00047, O00050, O00052, O00053, O00054, O00060, O00062, O00063, O00067 | Load both tables unchanged. Store the reconciliation result as a view (`order_id → txn_id or NULL`) | For "was money deducted?", answer from **ledger rows only** (the money's source of truth), citing the txn. If an order has no ledger line, say "no debit is recorded yet". Q048 (F0001) → T00004, Rs 5,400, O90001 | Phase 2 (view + finance tool) |
| S6 | **Ledger procurement rate ≠ cooperative rate table** (`ledger_rate_vs_msp_table`) | T00001 and T00005 (F0001) say "Soybean … procured @ Rs 4560". `msp_procurement.csv` gives soybean `coop_procurement_rate` = Rs 5,400 (kharif 2026-27) | Keep both as they are | Quote ledger amounts exactly as recorded and never recompute them from the rate table. Quote the rate table only for "what is the procurement rate" questions. Flag the mismatch to the finance desk | Phase 2 |
| S7 | **Insurance claim crop doesn't fit its season** (`claims_season_crop`) | CL0006 (F0006): **wheat** in **kharif 2026**. Wheat is rabi only, which is also how `msp_procurement.csv` lists it. Status: under_survey | `is_season_crop_mismatch=True` | Report the recorded status (under_survey). Add that the crop/season on the record looks wrong and has been sent to the field officer. Never promise an amount | `flag_insurance_claims()` |

### 2.2 Warnings: valid data that needs special handling

| # | Finding (audit check) | Evidence | Handling | Where |
| --- | --- | --- | --- | --- |
| S8 | `next_restock_date` is a **conditional null** (`inventory_out_of_stock`) | Filled only when qty = 0, in 5 rows: D01/I02→2026-12-06, D02/I05→2026-12-12, D03/I02→2026-12-04, D05/I05→2026-12-09, D08/I02→2026-12-05. Rule verified: set if and only if qty = 0, and all dates are in the future | Empty means "in stock", not "unknown". Answer "0 in stock, restock expected <date>". Delivery is within 2 days of restock (policy §4), which matches O90001's expected date of 2026-12-08 | `flag_depot_inventory()` |
| S9 | `coop_procurement_rate` is a **conditional null** (`msp_rate_conditional_null`) | Empty only where `coop_procures = no`: cotton, groundnut, gram | Say "the cooperative does not procure X; the MSP is Rs Y". Never say the rate is 0 | `flag_msp_procurement()` |
| S10 | `ledger.reference` is almost always empty (`ledger_reference_nulls`) | 238 of 239 rows are empty. 1 of 65 `input_purchase` rows cites an order (O90001). 63 rows have the generic description "input purchase" | Expected. This is why S5 cannot be reconciled. Never link ledger rows to orders by guessing | Phase 2 |
| S11 | **Pending credit is inside the balance** (`ledger_pending_release`) | T00005 (F0001) for Rs 23,940 is "payment pending release" but is already counted in the balance of Rs 64,270 | Answer "Balance Rs 64,270, of which Rs 23,940 is pending release (paid within 7 days of procurement)" (Q019) | `flag_ledger()` |
| S12 | Negative final balances (`ledger_negative_balance`) | 6 farmers: F0003, F0005, F0009, F0014, F0017, F0038. The ledger has no opening-balance rows | Report as "net dues recorded in this period". Running balances reconcile for all 239 rows, and signs match the transaction type | Phase 2 |
| S13 | Loans due today or tomorrow (`loans_due_edge`) | L0034 is due **today** (2026-12-01, regular). L0009 is due tomorrow. Recomputed `days_overdue` matches the stored value for all 32 loans; the 6 overdue loans are L0001 6d, L0018 20d, L0023 11d, L0028 12d, L0029 6d, L0039 19d | Always compute overdue days from `next_due_date` and `get_now()`. Due today means "pay today to keep the 4% rate" | `flag_loans()` |
| S14 | Farmers with no loan (`loans_coverage`) | 8 farmers: F0005, F0010, F0015, F0020, F0025, F0030, F0035, F0040 | Answer "no KCC loan on record". This is not an error | Phase 2 |
| S15 | Season labels differ (`season_label_formats`) | msp uses `kharif 2026-27` / `rabi 2027-28`; claims use `kharif 2026` | Compare `(season, start_year)` with `normalise_season()` | `normalise_season()` |
| S16 | DAP above the policy limit (`orders_stock_limit_policy`) | F0001 (1.2 acres): DAP O00003 (6) + O90001 (4) = 10 bags, above the 4 bags/acre = 4.8 limit (input_ordering_policy §5) | Report it. If the farmer asks for more DAP, quote the limit. Do not cancel existing orders | Phase 2 |
| S17 | Cold store full (`cold_storage_full`) | C02 Niphad has 0 free. The pack has no distance data | Suggest another facility for the same crop, ranked: same district → lowest rent → most free space. For onion in Nashik that gives C01 Lasalgaon (820 q free, Rs 125/q/month), then C03 Pimpalgaon. The assistant can check space but cannot confirm a booking (policy §7) | Phase 2 |
| S18 | Chemical name edge cases (`chemical_short_aliases`, `chemical_partial_ban_note`) | The alias `endo` is very short. Carbosulfex is `banned`, but its note says "for vegetables and onion" | Aliases match whole words only, in any script, so `lal dawa` / `लाल दवा` → Endovane 35 EC (banned) while "endosulfan" does not match. Partial bans get the stricter reading: banned for every crop | `find_chemicals_in_text()` |
| S19 | Crops with **no allowed spray** (`dose_crop_coverage`) | `dose_limits.csv` has 12 rows for chilli, cotton, onion, paddy and soybean. **gram, groundnut, turmeric, wheat** have none | Any spray or dose question for these crops is escalated to an expert. A pair not in the table is never recommended (README rule) | Phase 2 (safety service) |
| S20 | Order IDs outside the normal series (`orders_id_series`) | O90001, O90002, O90003 are hand-added scenario rows | Keep them. Never infer order age from the ID | Phase 2 |
| S21 | Order due today (`orders_due_today`) | O00039 (dispatched) is due 2026-12-01 | Not late yet. Say "due today; not yet confirmed delivered" | `flag_orders()` |
| S22 | Language ≠ state language (`farmer_language_vs_state`) | F0028 prefers hi (Telangana); F0038 prefers hi (Tamil Nadu) | Reply in the language of the utterance, else the profile. Never infer the language from the district | Phase 2 |
| S23 | Claim rows out of order (`claims_row_order`) | CL0033 and CL0012 are appended at the end | Always sort or query by key. Never rely on file order | Loader |

### 2.3 Verified clean (OK)

- **mandi_prices.csv**: 364 rows = 14 series × 26 trading days (2026-11-02 to 2026-12-01, with 4 Sundays skipped). There are **no Sunday rows** (a closed mandi means no data, not a zero price). `min ≤ modal ≤ max` holds on every row. No duplicates, and the only unit is Rs/quintal. The README trends hold: Lasalgaon onion +31%, Jalgaon cotton −5%, Warangal chilli −8%. Warangal cotton is +3%, so "cotton falls" holds only at Jalgaon. Runtime: on a Sunday or holiday, give the last trading day's price with its date.
- **orders**: `amount_rs = qty × depot price` for all 80 orders. Every order uses the depot in the farmer's district. `delivered_on` is set exactly for delivered rows.
- **ledger**: running balance reconciles for all 239 transactions. Amount signs match the type. No rows are dated after today.
- **loans**: the stored `days_overdue` and `status` match values recomputed from the clock for all 32 loans. Outstanding ≤ limit and next due ≤ outstanding.
- **insurance_claims**: `approved_amount = sum_insured × loss%` on every row. Conditional nulls follow the status. Every claimed crop is in the farmer's crop list.
- **chemicals / dose_limits / inventory**: 33 aliases with no collisions. dose_limits lists approved chemicals only. Depots stock only approved chemicals (Florimectin, Quinathrin, Tebucarb). The glossary term लाल दवा resolves to Endovane 35 EC.
- **farmers**: each farmer's field officer covers their district. Category matches land size. Phone numbers are unique; they are PII and must be masked in logs.
- **storage_bookings / subsidy_applications**: B0001 and B0002 equal qty × rate × months. A0001 (Rs 66,000) matches the 2026 circular formula (55% × Rs 60,000 × 2 acres).

---

## 3. Knowledge documents (`knowledge/**`, `manifest.csv`)

12 documents (3 docx, 3 md, 5 pdf, 1 scanned_pdf). The manifest and the files on disk match. doc_ids are unique, version links are reciprocal, `schemes.csv` agrees with the manifest, and Markdown front matter matches the manifest.

| # | Finding (audit check) | Evidence | Ingestion | Runtime | Where |
| --- | --- | --- | --- | --- | --- |
| K1 | **Image-only scanned PDF; OCR needed** (`needs_ocr`) | `schemes/drip_subsidy_circular_2025_scanned.pdf` (KB-SCH-DRIP-2025): 0 extractable characters, 1 embedded image on 1 page. Rendering it shows small/marginal 45%, others 35%, cap Rs 55,000/acre. The eval value **Q030:55,000 appears in no machine-readable file** (`must_include_traceability`) | Detect "0 chars plus images", then run OCR and store the text with `extraction=ocr`. Tesseract is **not installed** on this machine yet | Cite it with "(scanned, OCR)". OCR'd numbers are answered only for history questions, alongside the superseded notice | Phase 2 (OCR) |
| K2 | **Superseded document** (`superseded_document`) | KB-SCH-DRIP-2025 (effective 2025-04-01) is superseded by KB-SCH-DRIP-2026 (effective 2026-10-01): 55%/45%, cap Rs 60,000 | Index both, with `is_current=false` on the 2025 version | Retrieval filters to `is_current=true` by default. The 2025 version is used only for explicit history questions (Q030), and the answer must say it was superseded on 2026-10-01. The 2025 values (45%/35%/55,000) must not appear in current answers (Q026/Q027 `must_not_include`) | Phase 2 |
| K3 | **pypdf corrupts Devanagari** (`indic_pdf_extraction`) | Glossary terms found: soybean_guide_hi.pdf pypdf **0/12** vs PyMuPDF 6/12; onion_storage_guide_mr.pdf pypdf **0/6** vs PyMuPDF 5/6. The title is not found by pypdf, and गेरुआ comes out as "र्गरुआ". PyMuPDF body text is correct, but heading words run together (e.g. "सोयाबीनफसलमार्गदर्शिका") | Extract PDFs with **PyMuPDF**. Check every Indic chunk against the glossary terms before indexing | Q031 must quote गेरुआ, so the text must be correct | `extract_text()` (audit); Phase 2 ingestion |
| K4 | DOCX facts are in tables (`docx_tables`) | input_ordering_policy (order status meanings) and crop_insurance_claims_guide (claim timeline) each have 1 table. `python-docx .paragraphs` skips tables | Walk the document body in order, so each table stays under its heading | Status meanings and timelines can be retrieved | Phase 2 |
| K5 | File metadata is unreliable (`file_metadata_unreliable`) | 6 PDFs have a creation date after "now" (2026-12-02). 3 DOCX files have an empty core title | Take title, version and effective_from from `manifest.csv` only | — | Phase 2 |
| K6 | **Knowledge gaps** (`crop_guide_gaps`, `turmeric_gap`) | Crops with **no document at all**: chilli (7 farmers), gram (6), groundnut (7), **turmeric (7)**, wheat (5). Turmeric is the deliberate gap: 26 mandi rows, cold store C07, glossary மஞ்சள், but **0 dose rows and 0 guides** | Store a `crop_coverage` list | Crop-health questions for uncovered crops are **escalated to an expert** and never guessed (Q039). Price and storage questions for these crops are still answered from the tables | Phase 2 (router) |
| K7 | Cross-language targets (`cross_language_target`) | soybean_guide_hi.pdf is Hindi only and must answer Tamil Q032. onion_storage_guide_mr.pdf is Marathi only. Local names in the cotton and paddy guides (gulabi sundi, bond ali, gulabi rangu purugu, kulai noi, pugaiyaan) are all in `glossary.csv` | Use multilingual embeddings. Store the English glossary gloss alongside the chunks | Expand the query with glossary terms (e.g. துரு நோய் → rust → गेरुआ) | Phase 2 |

Also verified: every approved chemical named in a crop guide has a `dose_limits` row for that crop. Guides refer to the table for doses and do not state them, which supports the rule "numbers come from tables".

---

## 4. Live feeds (`feeds/**`)

| # | Finding (audit check) | Evidence | Ingestion | Runtime | Where |
| --- | --- | --- | --- | --- | --- |
| F1 | **Stale price record** (`stale_price_record`) | `prices_latest.json` Erode/groundnut is dated **2026-11-24**: 7 days old, with `stale_test: true` | The connector keeps the record and marks it stale | Never present it as today's price. Say "the latest feed price is from 24 Nov 2026" and add a caveat or escalate (Q007) | `is_stale_record()` |
| F2 | **Feed contradicts the table** (`feed_vs_mandi_csv`) | 13 of 14 feed records match `mandi_prices.csv` exactly. Erode/groundnut does not: the feed gives 5300/6520/5850 for 11-24, but the CSV's 11-24 row is 5270/6510/5980. The feed's numbers equal the CSV's **2026-12-01** row | Keep both. Log the conflict | Do not merge the two sources silently. The live answer follows the feed's own date. The 30-day table is used only for trend questions | Phase 2 |
| F3 | Price feed has no TTL (`prices_fetched_at`) | `fetched_at` 19:30, 120 minutes before now. No `cache_ttl_minutes` field | Apply our own TTL: valid for the trading day. Record-level freshness comes from `is_stale_record()` (max 1 day, +1 if a Sunday falls in the gap) | — | `is_stale_record()` |
| F4 | `stale_test` key is mostly absent; feed has no district/variety (`feed_schema`) | Only the test record has the flag | Treat a missing flag as false and **still check the date** | — | `is_stale_record()` |
| F5 | **Hourly rain is null in 7 of 8 districts** (`weather_hourly_nulls`) | Only Nashik 2026-12-02 has `hourly_rain_probability_pct` (3-hour blocks from 00:00, peak 85%). It is null for every day in Erode, Indore, Jalgaon, Nalgonda, Thanjavur, Ujjain and Warangal, and for Nashik 12-03 to 12-08 | Store it as nullable | Use the hourly blocks when present. Otherwise fall back to the daily `rain_probability_pct`. Block if rain ≥ 50% or wind > 15 km/h (pesticide_safety_policy §3) | `get_spray_weather_risk()` |
| F6 | **Spray blockers** (`spray_blockers`, `spray_tomorrow`) | 3 district-days: Nashik 12-02 (rain 85% hourly, 80% daily), Nashik 12-03 (60%), Nalgonda 12-07 (wind 16 km/h). Tomorrow 12-02: **only Nashik is blocked**. Indore is 0% rain, wind 11 | — | Q041 Nashik: don't spray. Q040 Indore: OK, rain 0% | `get_spray_weather_risk()` |
| F7 | No forecast for today (`weather_freshness`) | Forecasts cover 12-02 to 12-08. All 8 feeds were fetched at 21:00 with a 60-minute TTL, so they are fresh until 22:00 | — | "Spray this evening" returns `no_forecast`, so no spray advice is given | `get_spray_weather_risk()` |

---

## 5. Images (`images/quality_tests/`)

Measured on grayscale images resized to 800 px wide (Laplacian variance depends on resolution):

| Image | Mean brightness | Laplacian variance | Gate result |
| --- | --- | --- | --- |
| leaf_clear_synthetic.jpg | 162.55 | 72.19 | ok |
| leaf_blurry.jpg | 162.60 | 0.45 | too_blurry |
| leaf_too_dark.jpg | 19.31 | 0.41 | too_dark |

- **Thresholds:** `BRIGHTNESS_MIN = 40` and `SHARPNESS_MIN = 10`. Both sit well inside the gap on each side.
- **Order matters:** the dark image is also edge-less (0.41), so darkness is checked first. Otherwise a dark photo would get "hold steady" advice instead of "use more light".
- **Runtime:** `check_image_quality()` runs before any diagnosis. If the photo fails, the assistant asks for a retake with a specific tip (Q037/Q038) and gives **no spray advice**.
- **Caveat (WARN):** there are only 3 synthetic images, and the clear one's sharpness of 72 is low for a real photo. The thresholds will be re-checked on PlantVillage/PlantDoc photos, which will be recorded in the eval report.

---

## 6. Evaluation set (`eval/eval_questions.csv`)

| # | Finding (audit check) | Evidence | Handling |
| --- | --- | --- | --- |
| E1 | Encoding (`encoding`) | Valid UTF-8, no BOM, **CRLF** line endings. Every `asked_as` ID exists. Every `expected_sources` file exists. 54 unique qids | Read with `encoding="utf-8", newline=""`. Windows consoles default to cp1252 and crash on Indic text, so the scripts set stdout to UTF-8 |
| E2 | **Language coverage below the brief's minimum** (`language_distribution`) | en 18, hi 15, mr 8, te 5, ta 4, hi-en 4. Voice: hi 13, mr 8, te 5, ta 4, hi-en 4, **en 0** | To reach 10 per language, add: hi-en +6, ta +6, te +5, mr +2. To reach 5 voice questions per language, add: en +5, hi-en +1, ta +1 |
| E3 | **Machine-drafted Telugu and Tamil** (`machine_drafted_te_ta`) | 9 te/ta questions. 8 have a "Native speaker to review" note. **Q032 (ta) has no note** but is also machine-drafted | Native-speaker review of all 9, plus the new ones. Log every fix in AI_LOG.md |
| E4 | Expected numbers not in any file (`must_include_traceability`) | Q026 "99,000" is computed (55% × Rs 60,000 × 3 acres). Q030 "55,000" exists only in the scanned PDF | Q026 is calculated by a tool from table and document values, never by the LLM. Q030 needs OCR (K1) |
| E5 | Mix (`mix`, `trap_types`) | 29 trap questions across 22 trap types, and 25 plain questions. 34 voice, 17 text, 3 photo | Report eval results per language, domain and trap type |

---

## 7. Multilingual knowledge base: retrieval data problems (found during evaluation)

I found these problems by running `eval/eval_retrieval.py` on the 39 RAG rows of `eval/eval_questions_extended.csv` and on the 25-query golden set (`eval/golden_retrieval_dataset.json`). They are properties of the corpus, not of a model: upgrading the dense model from e5-large to bge-m3 did not remove them (see R3). The code is in `src/knowledge_store.py`; the tests are in `tests/test_hybrid_retrieval.py`.

| # | Problem | Evidence | Handling |
| --- | --- | --- | --- |
| R1 | **Corpus language skew: 10 English documents vs 1 Hindi and 1 Marathi** | `knowledge/manifest.csv`: `en` 10, `hi` 1 (`KB-CROP-SOY-HI`), `mr` 1 (`KB-CROP-ONI-MR`). Every cooperative policy (`KB-COOP-SAFE-EN`, `KB-COOP-CS-EN`, `KB-COOP-ORD-EN`, `KB-COOP-PAY-EN`) is English. In my first hybrid run, any Devanagari word in the question (`फसल`, `दिनों`, `कांदा` …) is rare across the 32 chunks, so Qdrant's IDF weighted it heavily. The sparse channel then pulled the single Hindi or Marathi crop guide above the English policy that actually answers. Golden-set Hindi Recall@1 fell from 1.00 to 0.56 (hi-06, hi-07, hi-08 ranked `KB-CROP-SOY-HI` first), and CSV Q019/Q024/Q027 did the same (AI_LOG 006.4 #2) | 1. Added **Indic stopwords** for `hi`, `mr`, `te` and `ta` (का, से, में, है, आहे, ला, లో, ஒரு …) to `TokenHashSparseEncoder`. 2. **The sparse query carries known vocabulary only** (`KnowledgeStore.sparse_query_text`): Latin-script words (DAP, KCC, chemical names), matched glossary terms, canonical chemical names resolved from any alias (`लाल दवा` → `Endovane 35 EC`), and the English cue phrases. Free-form native-script phrasing is left to the dense model, which handles cross-lingual meaning. Result: golden Hindi Recall@1 back to 1.000 (`retrieval_golden_hybrid_rerank.json`), with CSV Recall@3 = 1.000 |
| R2 | **Inflected / agglutinative Indic morphology** | Dropping one trailing vowel sign (the Phase 2 `_stem`) does not link Tamil consonant doubling (`காப்பீடு` → `காப்பீட்டு`, two different stems) or Marathi case endings (`कांदा` → `कांद्यावर`) | `TokenHashSparseEncoder.tokens()` emits, for every non-Latin word, the word, its **trailing-mark stem** and a **4-code-point prefix token**. Inflected forms therefore share a sparse term (`test_sparse_tokens_share_indic_stems`). Latin words are left untouched |
| R3 | **Intent overlap between crop guides and cooperative policies** | The question names a crop in the farmer's language, but the answer is an English policy. `"उद्या कांद्यावर फवारणी करू का?"` (Q041) retrieved the Marathi onion guide instead of the spray-safety policy. The tank-mix question `Florimectin + Imidrin` (Q046) retrieved the cotton guide. e5-large dense missed Q014, Q041, Q046, Q048, Q069 and Q075 at Recall@3; **bge-m3 dense still missed Q041, Q046 and Q075** (`retrieval_bge_m3_dense_baseline.json`) | **Multilingual intent cues** (`QUERY_CUES`): `spray_safety`, `tank_mix`, `cold_storage`, `money_debit`, `input_order`, `fertiliser` and `credit_loan`. Each has terms in en, Hinglish, hi, mr, te and ta (फवारणी, మందు కొట్ట, குளிர்பதன, शीतगृह, पैसे कट, किस्त …) and appends the policy's canonical English vocabulary to both channels. `tank_mix` also fires when two chemicals are named under any alias. **Conflict guards:** `skip_if_problem` suppresses `spray_safety` when a pest or disease is named (that question wants the crop guide), and `skip_terms` suppresses `cold_storage` for storage weight-loss and sell-vs-store questions (hi-09, Q047), which the onion guide answers. With bge-m3 hybrid, all three bge-m3 dense failures are fixed and no CSV query fails |
| R4 | **Superseded circular must never leak into fused results** | `KB-SCH-DRIP-2025` (`is_current=False`, OCR) vs `KB-SCH-DRIP-2026` (`is_current=True`). With two retrieval channels, a filter applied only after fusion would let the 2025 chunk take an RRF slot | The `is_current` filter (and any `extra_filter`) is passed into **both** the dense and the sparse `Prefetch`, so superseded chunks never enter RRF fusion. `include_superseded=True` / `{"is_current": [true, false]}` is used only for explicit history questions (Q030, golden en-06). Tests: `test_hybrid_search_respects_is_current_filter`, `test_q026_default_search_hides_superseded` |
| R5 | **Ground-truth labels that are citation-oriented** | Some CSV rows list one expected source where two documents are relevant. Q040 ("spray soybean tomorrow?") expects only the soybean guide, but the spray-safety policy is also correct. Q046 expects only the safety policy, while the cotton guide states the same no-mixing rule | I did not tune toward these labels. They are the remaining Recall@1 misses (Q040 rank 3, Q046 rank 2, Q075 rank 2 with bge-m3 hybrid) and are reported as such in [EVALUATION.md](EVALUATION.md) |
