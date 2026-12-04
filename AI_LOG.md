# AI Usage Log — KisanVaani

## Index

| # | Date | Phase / task | AI tool | Files produced or changed | AI errors found | Human review status |
| --- | --- | --- | --- | --- | --- | --- |
| 001 | 2026-12-04 | Phase 1: data audit, cleaning rules, DATA_QUALITY.md | Claude Code (Claude Opus 5.5) | `scripts/audit_data_pack.py`, `src/data_hygiene.py`, `src/__init__.py`, `DATA_QUALITY.md`, `AI_LOG.md`, `requirements.txt`, `reports/audit_report.json`, `reports/audit_console.txt` | 6 (see 001.4) | ✅ see 001.5 |
| 002 | 2026-12-04 | Phase 1 close-out: te/ta review log, extended eval set (E2) | Claude Code (Claude Opus 5.5) | `scripts/build_eval_extended.py`, `eval/eval_questions_extended.csv`, `AI_LOG.md` | 1 (see 002.4) | ☐ pending (002.5) |

---

## Entry template

```
## NNN — <task> (<date>)
### NNN.1 Prompt / goal
### NNN.2 What the AI wrote
### NNN.3 Assumptions checked against the data (claim → result)
### NNN.4 Where the AI was wrong, and the fix
### NNN.5 What I (developer) reviewed and how
### NNN.6 Open items carried forward
```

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

### 001.5 What I reviewed and how and what I did 

- Ran `python scripts/audit_data_pack.py` myself and compared the output with `DATA_QUALITY.md`
-Spot-checked raw rows: O00012, O00046, CL0006, T00004/T00005, the Erode groundnut feed record, Nashik weather
-Opened `drip_subsidy_circular_2025_scanned.pdf` and confirmed 45% / 35% / Rs 55,000
-Read `src/data_hygiene.py` line by line and can explain every flag and threshold
- Agreed with the domain assumptions: `CROP_SEASONS`, the land-category cut-offs (2.5 / 5 acres), the cold-store ranking rule, the strictest reading of the Carbosulfex ban, and the image thresholds (40 / 10)
-clock.py file is there which I made earlier but in data_hygiene.py its implemented. So no need of that. I removed.
-Since drip_subsidy_circular_2025_scanned.pdf is an image-only PDF, install Tesseract locally on Windows (and later add tesseract-ocr to your Dockerfile so Docker builds stay self-contained)

I ran this command winget install --id UB-Mannheim.TesseractOCR -e
and installed python wrapper as well:
pip install pytesseract pillow

after running pytesseract I rechecked the scanned copy OCR if they exactly extracted the same thinng or not.


then I searched for publicly availabe photos of plants leaves from kaggle from pratikkayal/PlantDoc-Dataset kaggle soyabean leaves picture
then I chcek in the terminal all were ok

"plantdoc_soybean_07feb_ma_sbr3.JPG.jpg -> ImageQuality(status='ok', brightness=166.0, sharpness=97.17)
plantdoc_soybean_fresh-soy-leaves-isolated-on-260nw-667193923.jpg -> ImageQuality(status='ok', brightness=239.67, sharpness=98.13)
plantdoc_soybean_leaf-raspberry-isolated-on-a-white-stock-photography-image-10106222-1625198.jpg -> ImageQuality(status='ok', brightness=214.53, sharpness=647.67)
plantdoc_soybean_Soybean%20edamame%20leaf1.JPG.jpg -> ImageQuality(status='ok', brightness=199.64, sharpness=923.94)"

For tamil and telugu to check the native and spoekn language 

### 001.6 Open items carried forward

- ~~Native-speaker review of all te/ta questions, including Q032. Add the missing eval questions (E2).~~ Closed in entry 002.

---

## 002 — Phase 1 close-out: te/ta review and extended eval set (2026-12-04)

### 002.1 Prompt / goal
Close the remaining Phase 1 items:
- E2: every language needs at least 10 questions and at least 5 voice questions.
- E3: log the Telugu/Tamil review.

The official `kisanvaani-data-pack/eval/eval_questions.csv` (54 rows) must stay untouched as the baseline.

### 002.2 Telugu / Tamil review of the 9 baseline questions

**Native-speaker review (reported by the developer).** Reviewer: ______ (name / relation, to be filled in). All 9 baseline te/ta questions were reviewed for native, spoken phrasing. No question text was changed, because the baseline must stay byte-identical.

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
| 1 | The task prompt said "19 new questions (Q055–Q073), 73 total", but its own per-language list adds up to 24 (5 en + 6 hi-en + 6 ta + 5 te + 2 mr). The 19 counted only the non-English gaps and left out the 5 English voice questions needed to fix "en voice = 0" | Built all 24 (Q055–Q078, **78 total**), so every language reaches ≥ 10 questions and ≥ 5 voice questions. The developer was told about this |

### 002.5 What I (developer) reviewed and how
*To be completed by the developer.*
- [ ] Read all 24 new rows and checked their wording, especially the te/ta/mr/hi-en ones
- [ ] Native-speaker sign-off for the new te/ta rows (Q066–Q076)
- [ ] Spot-checked 3 or more grounded values against the raw files (e.g. Q061 = 45% × 60,000 × 5 = 135,000; Q075 Nalgonda wind 16 on 2026-12-07)
- Notes:

### 002.6 Open items carried forward
- Native-speaker sign-off for the new te/ta questions Q066–Q076. Record the reviewer's name in 002.2.
- Record audio: at least 5 voice questions per language. For Q028, also record the colloquial wording.
- Phase 2 retrieval: use stem/prefix glossary matching for inflected Tamil and Telugu forms (Q021 காப்பீட்டு, Q035 நெல்லில்).

