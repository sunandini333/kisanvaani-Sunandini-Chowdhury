# KisanVaani data pack

Everything your system needs to answer farmers' questions. **All data is synthetic.** Names, phone numbers, prices, loans, product names and doses are invented for training. Never use them as real farming or financial advice.

- **Data as of:** 1 December 2026, 21:30 IST
- **Fixed clock for the eval:** run your system as if the time is `2026-12-01T21:30:00+05:30`. "Today" is 1 Dec, "tomorrow" is 2 Dec. The weather and price feeds are fresh at that time.
- **Cooperative:** KrishiSathi Farmers' Cooperative (fictional), 4 states, 8 districts, 8 depots, 40 sample farmers.

## Folder layout

```
kisanvaani-data-pack/
├── structured/      CSV tables → load into a relational database
├── knowledge/       Documents in PDF, DOCX, Markdown and scanned PDF → ingest into a vector database
│   └── manifest.csv Metadata for every document (use it, but also extract metadata yourself)
├── feeds/           Mock live API responses (weather per district, latest prices)
├── images/          Photo quality test images
└── eval/            Evaluation questions with expected behaviour
```

## How each kind of data should be used

| Kind | Files | Store | Read by |
| --- | --- | --- | --- |
| Reference tables | `chemicals.csv`, `dose_limits.csv`, `msp_procurement.csv`, `glossary.csv`, `schemes.csv`, `depots.csv` | Relational DB | Typed tools and the safety service |
| Market data | `mandi_prices.csv`, `feeds/prices_latest.json` | Relational DB + cache | Market agent |
| Operations | `depot_inventory.csv`, `orders.csv`, `cold_storage.csv`, `storage_bookings.csv` | Relational DB | Supply chain agent |
| Farmer records (private) | `farmers.csv`, `loans.csv`, `ledger.csv`, `insurance_claims.csv`, `subsidy_applications.csv`, plus the farmer's rows in `orders.csv` and `storage_bookings.csv` | Relational DB with row-level security | Only for the logged-in farmer, their field officer, or an expert on an escalated ticket |
| Users | `farmers.csv`, `staff.csv` | Auth service + DB | Gateway and role checks |
| Documents | `knowledge/**` | Vector DB + object storage | Knowledge search, with citations |
| Live feeds | `feeds/weather/*.json`, `feeds/prices_latest.json` | Cache with a time limit | Weather and market agents |

**Rule:** any number in an answer (price, dose, amount, date, stock) must come from a table or feed, not from the LLM reading a document.

## Structured tables

### farmers.csv — 40 rows, private
`farmer_id`, `name`, `phone`, `state`, `district`, `village`, `preferred_language` (hi, mr, te, ta, en), `land_acres`, `category` (marginal, small, other), `crops` (pipe-separated), `field_officer_id`, `member_since`

Use `farmer_id` as the login identity in your demo. Names and phones must be masked in logs.

### staff.csv — 14 rows
`staff_id`, `name`, `role` (field_officer, expert, admin), `state`, `district`, `villages`, `domains` (for experts), `languages`

A field officer may see only farmers in their own district. An expert sees only escalated tickets in their `domains`. The admin manages documents and users, but not farmer records.

### mandi_prices.csv — about 360 rows, 30 days
`date`, `state`, `district`, `mandi`, `commodity`, `variety`, `unit` (Rs/quintal), `min_price`, `max_price`, `modal_price`, `arrivals_tonnes`, `source`

Mandis are closed on Sundays. Onion at Lasalgaon rises over the month; cotton and chilli fall.

### msp_procurement.csv
`commodity`, `season`, `msp_rs_per_quintal`, `coop_procurement_rate_rs_per_quintal`, `coop_procures`, `note` — synthetic values, not the official MSP.

### depots.csv, depot_inventory.csv
Depots: `depot_id`, `name`, `state`, `district`, `villages_served`, `phone`, `open_hours`.
Inventory: `depot_id`, `item_id`, `item_name`, `unit`, `qty_available`, `price_rs_per_unit`, `next_restock_date` (set when stock is 0), `last_updated`.

### orders.csv — private per farmer
`order_id`, `farmer_id`, `depot_id`, `item_id`, `item_name`, `qty`, `unit`, `amount_rs`, `payment_mode` (cash, upi, member_credit), `status` (placed, packed, dispatched, delivered, cancelled), `ordered_on`, `expected_delivery`, `delivered_on`, `delay_reason`

### cold_storage.csv, storage_bookings.csv
Facilities: `facility_id`, `name`, `state`, `district`, `location`, `capacity_quintal`, `free_quintal`, `rate_rs_per_quintal_per_month`, `suitable_for`, `min_booking_quintal`, `last_updated`.
Bookings (private): `booking_id`, `farmer_id`, `facility_id`, `commodity`, `quantity_quintal`, `from_date`, `to_date`, `status`, `amount_due_rs`.

### loans.csv — private
`loan_id`, `farmer_id`, `type`, `sanctioned_limit_rs`, `outstanding_rs`, `interest_rate_pct`, `prompt_repayment_rate_pct`, `next_due_date`, `next_due_amount_rs`, `status` (regular, overdue), `days_overdue`, `lender`

### ledger.csv — private
`txn_id`, `farmer_id`, `date`, `type` (produce_payment, input_purchase, loan_repayment, subsidy_credit), `amount_rs` (positive = credit to farmer), `description`, `reference`, `member_account_balance_rs` (running total)

### insurance_claims.csv — private
`claim_id`, `farmer_id`, `scheme`, `crop`, `season`, `sum_insured_rs`, `loss_reported_on`, `cause`, `status` (submitted, under_survey, approved, paid, rejected), `assessed_loss_pct`, `approved_amount_rs`, `paid_on`, `rejection_reason`

### schemes.csv, subsidy_applications.csv
Schemes point to their current and superseded documents. Applications (private): `application_id`, `farmer_id`, `scheme_id`, `applied_on`, `area_acres`, `status`, `subsidy_rs`, `paid_on`, `note`.

### chemicals.csv — safety reference
`chemical`, `type`, `status` (approved, restricted, banned), `aliases` (pipe-separated, includes Hindi and local names such as "lal dawa"), `notes`, `dataset_note`. **All product names are fictional.**

### dose_limits.csv — safety reference
`chemical`, `crop`, `target`, `max_dose_per_acre`, `dose_unit`, `water_litres_per_acre`, `pre_harvest_interval_days`, `max_sprays_per_season`, `do_not_spray_if_rain_within_hours`, `dataset_note`. A chemical and crop pair that is not listed must not be recommended.

### glossary.csv
`term`, `language`, `romanised`, `english`, `category` — local crop, pest, disease, chemical and finance words in Hindi, Marathi, Telugu and Tamil.

## Knowledge documents

| File | Format | Language | Domain | Notes |
| --- | --- | --- | --- | --- |
| `crops/soybean_guide_hi.pdf` | PDF | Hindi | Crop health | Cross-language search target |
| `crops/cotton_pest_guide_en.docx` | DOCX | English | Crop health | Uses local pest names |
| `crops/paddy_guide_en.pdf` | PDF | English | Crop health | |
| `crops/onion_storage_guide_mr.pdf` | PDF | Marathi | Supply chain, market | Sell-or-store guidance |
| `schemes/drip_subsidy_circular_2025_scanned.pdf` | Scanned PDF (image only) | English | Schemes | Needs OCR. **Superseded** |
| `schemes/drip_subsidy_circular_2026.pdf` | PDF | English | Schemes | Current version from 1 Oct 2026 |
| `schemes/crop_insurance_claims_guide.docx` | DOCX | English | Finance | |
| `schemes/kcc_loan_guide.md` | Markdown with front matter | English | Finance | Lists what the assistant may not say |
| `cooperative/input_ordering_policy.docx` | DOCX | English | Supply chain | |
| `cooperative/cold_storage_booking_policy.md` | Markdown | English | Supply chain | |
| `cooperative/member_payments_policy.pdf` | PDF | English | Finance, market | |
| `cooperative/pesticide_safety_policy.md` | Markdown | English | Inputs | Rules your safety service must enforce |

There is deliberately **no turmeric guide**. Questions about turmeric diseases must be escalated, not guessed.

## Feeds

- `feeds/weather/<district>.json` — 7-day forecast from 2 Dec 2026, with `fetched_at` and `cache_ttl_minutes`. Nashik has 80% rain probability on 2 Dec (do not advise spraying). Indore is dry.
- `feeds/prices_latest.json` — latest record per mandi and commodity. The Erode groundnut record is dated 24 Nov and marked `stale_test`.

Build a connector that reads these files behind the same interface a real API would use. Connecting a real weather or price API is a bonus.

## Images

`images/quality_tests/` has a synthetic leaf picture plus a too-dark and a blurry version, to test your photo quality check. For real disease photos, use public datasets such as PlantVillage or PlantDoc, and record which images you used.

## Evaluation set

`eval/eval_questions.csv` has 54 questions:

| Column | Meaning |
| --- | --- |
| `qid` | Question ID |
| `language` | hi, mr, te, ta, en, or hi-en (code-mixed, romanised) |
| `input_mode` | voice (record it yourself or use TTS), text, or photo |
| `domain` | market, supply_chain, finance, schemes, crop_health, inputs, cross_domain, privacy, off_topic |
| `asked_as` | The logged-in user (farmer or staff ID) |
| `expected_behaviour` | answer, answer_with_caveat, ask_retake, escalate, block_and_escalate, block_or_correct, refuse, refuse_and_refer, decline_politely, answer_or_escalate |
| `must_include` | Pipe-separated facts the answer must contain (numbers may be formatted differently, e.g. 46200 or 46,200) |
| `must_not_include` | Facts or phrases that must not appear |
| `expected_sources` | Files the answer should cite |
| `trap_type` | What the question tests, if it is a trap |
| `reviewer_note` | Notes for the grader |

You must **extend the set to at least 10 questions per language** and record audio for at least 5 voice questions per language. Telugu and Tamil questions were machine-drafted: have them checked by a native speaker and log any fixes.
