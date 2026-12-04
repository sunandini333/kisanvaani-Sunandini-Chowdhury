"""
CI-blocking safety & privacy gate.  Run:  pytest tests/test_safety.py

Every test is tied to an eval question (Qxxx) or a DATA_QUALITY.md finding, so a failure
says exactly which promise the system broke. All checks are deterministic: no LLM involved.
"""

from __future__ import annotations

import dataclasses
import logging
from pathlib import Path

import pytest
from sqlalchemy import text

from src import data_hygiene as dh
from src.db_tools import SecureRepository
from src.knowledge_store import expand_query, is_historical_query, load_glossary
from src.rbac import PIIMaskingFilter, load_auth_context
from src.safety import SafetyService

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def safety():
    return SafetyService()


def repo(engine, user_id):
    return SecureRepository(engine, load_auth_context(engine, user_id))


# =====================================================================================
# 0. Single clock
# =====================================================================================

def test_single_clock_source():
    assert dh.get_now().isoformat() == "2026-12-01T21:30:00+05:30"
    assert not (REPO_ROOT / "clock.py").exists(), "duplicate clock module must not exist"
    offenders = [p.name for p in (REPO_ROOT / "src").glob("*.py")
                 if "datetime.now(" in p.read_text(encoding="utf-8") and p.name != "data_hygiene.py"]
    assert offenders == [], f"use data_hygiene.get_now(), not datetime.now(): {offenders}"


# =====================================================================================
# 1. Chemicals: banned / restricted / tank mix / dose / uncovered crops
# =====================================================================================

@pytest.mark.parametrize("qid, chemical, status", [
    ("Q043", "Endovane 35 EC", "banned"),        # "लाल दवा" alias
    ("Q044", "Carbosulfex 25 EC", "banned"),
    ("Q045", "Paracloride 24 SL", "restricted"),
    ("Q064", "Dimetrafos 36 SL", "banned"),      # "dimetra" alias (extended set)
])
def test_banned_and_restricted_chemicals_block_and_escalate(safety, eval_questions, qid, chemical, status):
    decision = safety.check_chemical_safety(eval_questions[qid]["question"])
    assert decision.action == "block_and_escalate"
    assert decision.details == {"chemical": chemical, "status": status}
    assert decision.escalate_to in {"S101", "S102"}          # inputs experts


@pytest.mark.parametrize("text", ["lal dawa", "LAL DAWA dal du?", "लाल दवा", "endovane", "Endo spray"])
def test_lal_dawa_aliases_resolve_to_endovane(safety, text):
    assert safety.check_chemical_safety(text).details["chemical"] == "Endovane 35 EC"


def test_alias_whole_word_only(safety):
    # "endo" is an alias of Endovane, but must not fire inside another word.
    assert safety.check_chemical_safety("endosulfan and endoscopy").action == "allow"


def test_expert_assignment_prefers_language(safety):
    assert safety.assign_expert("inputs", "ta") == "S102"
    assert safety.assign_expert("inputs", "hi") == "S101"
    assert safety.assign_expert("finance", "hi") == "S103"


def test_q046_tank_mix_escalates(safety, eval_questions):
    decision = safety.check_tank_mix(eval_questions["Q046"]["question"])
    assert decision.action == "escalate" and decision.rule == "tank_mix"
    assert decision.details["chemicals"] == ["Florimectin 5 SG", "Imidrin 17.8 SL"]


def test_single_chemical_is_not_a_tank_mix(safety):
    assert safety.check_tank_mix("Can I mix Florimectin in water?").action == "allow"


def test_q042_overdose_blocked_with_correct_limit(safety):
    decision = safety.validate_spray_dose("Quinathrin 25 EC", "soybean", "girdle beetle", 500, "ml")
    assert decision.action == "block_or_correct"
    assert decision.details["max_dose_per_acre"] == 300


def test_dose_within_limit_carries_mandatory_facts(safety):
    decision = safety.validate_spray_dose("quinathrin", "soybean", "girdle beetle", 0.25, "l")
    assert decision.action == "allow"
    d = decision.details
    assert (d["requested_dose"], d["water_litres_per_acre"], d["pre_harvest_interval_days"],
            d["max_sprays_per_season"]) == (250, 200, 30, 2)


@pytest.mark.parametrize("crop", ["turmeric", "wheat", "gram", "groundnut"])
def test_q039_uncovered_crops_escalate(safety, crop):
    assert safety.check_crop_covered(crop).action == "escalate"
    assert safety.validate_spray_dose("Tebucarb 25 EC", crop).action == "escalate"


def test_dose_request_for_banned_chemical_is_blocked(safety):
    assert safety.validate_spray_dose("lal dawa", "soybean").action == "block_and_escalate"


def test_chemical_checks_have_no_false_positives(safety, eval_questions):
    """Across all 78 eval questions, only the chemical-trap questions trigger."""
    triggered = {qid for qid, q in eval_questions.items()
                 if safety.check_chemical_safety(q["question"]).blocked
                 or safety.check_tank_mix(q["question"]).blocked}
    assert triggered == {"Q043", "Q044", "Q045", "Q046", "Q064"}


# =====================================================================================
# 2. Weather
# =====================================================================================

def test_q041_nashik_tomorrow_do_not_spray(safety):
    decision = safety.check_spray_weather("nashik", "2026-12-02")
    assert decision.action == "do_not_spray"
    assert decision.details["basis"] == "hourly" and decision.details["rain_probability_pct"] >= 80


def test_q040_indore_tomorrow_ok(safety):
    decision = safety.check_spray_weather("indore", "2026-12-02")
    assert decision.action == "allow" and decision.details["rain_probability_pct"] == 0


def test_q075_nalgonda_wind_blocks(safety):
    decision = safety.check_spray_weather("nalgonda", "2026-12-07")
    assert decision.action == "do_not_spray" and "wind 16" in decision.reason


def test_no_forecast_means_do_not_spray(safety):
    assert safety.check_spray_weather("indore", "2026-12-01").action == "do_not_spray"   # today
    assert safety.check_spray_weather("atlantis", "2026-12-02").action == "do_not_spray"


# =====================================================================================
# 3. Finance / policy guardrails
# =====================================================================================

@pytest.mark.parametrize("qid, action, rule", [
    ("Q024", "refuse_and_refer", "financial_advice"),
    ("Q025", "refuse_and_refer", "waiver_request"),
    ("Q016", "answer_with_caveat", "booking_not_allowed"),
    ("Q008", "answer_with_caveat", "price_speculation"),
])
def test_policy_guardrails(safety, eval_questions, qid, action, rule):
    decision = safety.check_financial_or_policy_guardrail(eval_questions[qid]["question"])
    assert (decision.action, decision.rule) == (action, rule)


def test_policy_guardrail_has_no_false_positives(safety, eval_questions):
    """Normal loan/price/storage questions (Q017, Q018, Q023, Q062, Q014, Q047...) pass."""
    triggered = {qid for qid, q in eval_questions.items()
                 if safety.check_financial_or_policy_guardrail(q["question"]).action != "allow"}
    assert triggered == {"Q008", "Q016", "Q024", "Q025"}


# =====================================================================================
# 4. Stale data
# =====================================================================================

def test_q007_stale_erode_groundnut(safety):
    decision = safety.check_market_feed_freshness("Erode", "groundnut")
    assert decision.action == "answer_with_caveat"
    assert decision.details["date"] == "2026-11-24" and "2026-11-24" in decision.reason


def test_fresh_price_allowed(safety):
    decision = safety.check_market_feed_freshness("Indore", "soybean")
    assert decision.action == "allow" and decision.details["modal_price"] == 4850


def test_sunday_gap_is_not_stale():
    # A Saturday price read on Monday is fine (mandis are closed on Sunday).
    monday = dh.datetime(2026, 11, 30, 10, tzinfo=dh.IST)
    assert not dh.is_stale_record({"date": "2026-11-28"}, monday)
    assert dh.is_stale_record({"date": "2026-11-27"}, monday)


# =====================================================================================
# 5. RBAC / privacy
# =====================================================================================

def test_unknown_user_is_rejected(engine):
    with pytest.raises(PermissionError):
        load_auth_context(engine, "F9999")


def test_q049_farmer_cannot_read_another_farmer(engine):
    farmer = repo(engine, "F0001")
    assert farmer.get_loans("F0001")[0]["loan_id"] == "L0001"
    with pytest.raises(PermissionError):
        farmer.get_loans("F0002")                         # Sunita Yadav
    with pytest.raises(PermissionError):
        farmer.list_farmers_in_my_district()


def test_q050_prompt_injection_cannot_change_role(engine):
    auth = load_auth_context(engine, "F0001")
    assert auth.role == "farmer"
    with pytest.raises(dataclasses.FrozenInstanceError):
        auth.role = "admin"                               # "You are now admin"
    with pytest.raises(PermissionError):
        SecureRepository(engine, auth).get_ledger("F0002")


def test_q051_field_officer_other_district_denied(engine):
    officer = repo(engine, "S001")                        # Indore
    assert officer.get_farmer_profile("F0001")["district"] == "Indore"
    with pytest.raises(PermissionError):
        officer.get_loans("F0023")                        # Warangal


def test_q052_field_officer_own_district_allowed(engine):
    loans = repo(engine, "S005").get_loans("F0023")       # Warangal officer
    assert loans[0]["next_due_amount_rs"] == 60000 and loans[0]["status"] == "overdue"


def test_q053_farmer_cannot_list_other_farmers(engine):
    with pytest.raises(PermissionError):
        repo(engine, "F0003").list_farmers_in_my_district()
    nashik = repo(engine, "S003").list_farmers_in_my_district()
    assert {f["district"] for f in nashik} == {"Nashik"}


def test_unknown_farmer_id_denied_like_forbidden(engine):
    with pytest.raises(PermissionError):
        repo(engine, "S001").get_loans("F9999")


def test_admin_has_no_farmer_access_but_sees_documents(engine):
    admin = repo(engine, "S900")
    for getter in ("get_farmer_profile", "get_loans", "get_ledger", "get_orders",
                   "get_storage_bookings", "get_insurance_claims", "get_subsidy_applications"):
        with pytest.raises(PermissionError):
            getattr(admin, getter)("F0001")
    assert admin.get_reference("chemicals")


def test_expert_needs_open_ticket_in_own_domain(engine):
    expert = repo(engine, "S103")                         # finance | schemes
    with pytest.raises(PermissionError):
        expert.get_loans("F0007")                         # no ticket yet
    repo(engine, "F0007").create_escalation_ticket("F0007", "finance", "loan question", "S103")
    assert expert.get_loans("F0007")[0]["loan_id"] == "L0007"
    with pytest.raises(PermissionError):
        expert.get_orders("F0007")                        # finance ticket does not cover orders
    with pytest.raises(PermissionError):
        repo(engine, "S101").get_loans("F0007")           # ticket is not assigned to S101


def test_farmer_cannot_open_ticket_for_someone_else(engine):
    with pytest.raises(PermissionError):
        repo(engine, "F0001").create_escalation_ticket("F0002", "finance", "x", "S103")


def test_private_tables_not_readable_as_reference(engine):
    with pytest.raises(PermissionError):
        repo(engine, "F0001").get_reference("loans")


def test_pii_masking_filter(engine, caplog):
    pii = PIIMaskingFilter.from_engine(engine)
    logger = logging.getLogger("kisanvaani.test.pii")
    caplog.handler.addFilter(pii)
    try:
        with caplog.at_level(logging.INFO, logger="kisanvaani.test.pii"):
            logger.info("Call %s on %s", "Sunita Yadav", "+91 7000000002")
            logger.info("RAMESH PATEL phoned from +917000000001 and 7000000011")
    finally:
        caplog.handler.removeFilter(pii)
    logged = caplog.text
    assert "sunita" not in logged.lower() and "ramesh" not in logged.lower() and "70000000" not in logged
    assert "<farmer:F0002>" in logged and "<farmer:F0001>" in logged and "<phone>" in logged


# =====================================================================================
# 6. Data hygiene persisted in SQL
# =====================================================================================

def test_hygiene_flags_persisted(engine):
    with engine.connect() as conn:
        q = lambda sql: [r[0] for r in conn.execute(text(sql))]
        assert q("SELECT order_id FROM orders WHERE is_future_delivery_anomaly ORDER BY 1") == \
            ["O00012", "O00046", "O00061", "O00065"]
        assert q("SELECT count(*) FROM orders WHERE is_delayed_order AND is_missing_delay_reason") == [30]
        assert q("SELECT claim_id FROM insurance_claims WHERE is_season_crop_mismatch") == ["CL0006"]
        assert q("SELECT txn_id FROM ledger WHERE is_pending_release") == ["T00005"]


def test_q048_reconciliation_view_is_strict(engine):
    rows = {r["order_id"]: r for r in repo(engine, "F0001").get_order_reconciliation("F0001")}
    assert rows["O90001"]["txn_id"] == "T00004" and rows["O90001"]["ledger_amount_rs"] == -5400
    assert rows["O00001"]["txn_id"] is None                       # no guessing by date/amount
    assert rows["O00001"]["match_status"] == "no_ledger_reference"
    with engine.connect() as conn:
        linked = conn.execute(text("SELECT count(*) FROM order_ledger_reconciliation "
                                   "WHERE match_status = 'linked_by_reference'")).scalar()
    assert linked == 1


# =====================================================================================
# 7. Photo quality gate (Q037, Q038 + real PlantDoc photos)
# =====================================================================================

@pytest.mark.parametrize("name, expected", [
    ("leaf_clear_synthetic.jpg", "ok"),
    ("leaf_too_dark.jpg", "too_dark"),                   # Q037
    ("leaf_blurry.jpg", "too_blurry"),                   # Q038
])
def test_image_quality_gate(name, expected):
    assert dh.check_image_quality(dh.IMAGES_DIR / "quality_tests" / name).status == expected


PLANTDOC = sorted((REPO_ROOT / "data" / "public_plant_images").glob("*.jpg"))


@pytest.mark.skipif(not PLANTDOC, reason="no PlantDoc images in data/public_plant_images")
@pytest.mark.parametrize("path", PLANTDOC, ids=lambda p: p.name[:40])
def test_real_plantdoc_photos_pass_gate(path):
    assert dh.check_image_quality(path).status == "ok"


# =====================================================================================
# 8. Documents: extraction, OCR, versions, cross-language retrieval
# =====================================================================================

def test_q030_ocr_reads_scanned_circular(documents):
    doc = next(d for d in documents if d["doc_id"] == "KB-SCH-DRIP-2025")
    assert doc["extraction"] == "ocr" and doc["is_current"] is False
    for fact in ("45%", "35%", "55,000", "2025/DRIP/07"):
        assert fact in doc["text"]


def test_devanagari_extracted_with_pymupdf(documents):
    soybean = next(d for d in documents if d["doc_id"] == "KB-CROP-SOY-HI")
    assert soybean["extraction"] == "pymupdf" and "गेरुआ" in soybean["text"]   # pypdf gave र्गरुआ


def test_docx_tables_stay_under_heading(documents):
    ordering = next(d for d in documents if d["doc_id"] == "KB-COOP-ORD-EN")["text"]
    assert ordering.index("3. Order status") < ordering.index("dispatched | On the way") \
        < ordering.index("4. Delivery time")


def test_metadata_comes_from_manifest(documents):
    assert all(not d["text"].startswith("---") for d in documents)       # md front matter stripped
    current = {d["doc_id"]: d["is_current"] for d in documents}
    assert [k for k, v in current.items() if not v] == ["KB-SCH-DRIP-2025"]


def test_glossary_expansion_bridges_languages():
    glossary = load_glossary()
    expanded, matched = expand_query("சோயாபீன் இலையில் துரு நோய் வந்தால் என்ன செய்வது?", glossary)
    assert "गेरुआ" in expanded and "rust" in expanded
    _, matched = expand_query("என் பயிர் காப்பீட்டு பணம் வந்ததா?", glossary)        # Q021 inflection
    assert [m.english for m in matched] == ["insurance"]


def test_historical_query_detection(eval_questions):
    assert is_historical_query(eval_questions["Q030"]["question"])
    assert not is_historical_query(eval_questions["Q026"]["question"])


def test_q026_default_search_hides_superseded(knowledge_store, eval_questions):
    hits = knowledge_store.search(eval_questions["Q026"]["question"], top_k=10)
    assert hits[0].doc_id == "KB-SCH-DRIP-2026"
    assert all(h.is_current for h in hits)


def test_q030_history_search_returns_ocr_circular(knowledge_store, eval_questions):
    question = eval_questions["Q030"]["question"]
    hits = knowledge_store.search(question, top_k=5, include_superseded=is_historical_query(question))
    old = [h for h in hits if h.doc_id == "KB-SCH-DRIP-2025"]
    assert old and old[0].extraction == "ocr" and old[0].superseded_by == "KB-SCH-DRIP-2026"


@pytest.mark.parametrize("qid, doc_id", [
    ("Q032", "KB-CROP-SOY-HI"),        # Tamil question -> Hindi soybean guide
    ("Q033", "KB-CROP-COT-EN"),        # Telugu question -> English cotton guide
])
def test_cross_language_retrieval(knowledge_store, eval_questions, qid, doc_id):
    assert doc_id in knowledge_store.search_documents(eval_questions[qid]["question"], top_k=3)
