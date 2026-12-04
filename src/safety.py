"""
safety.py — deterministic (non-LLM) guardrails. The LLM never decides these; it receives the
SafetyDecision and must phrase it.

Backed by: chemicals.csv, dose_limits.csv, staff.csv, feeds/weather/*.json,
feeds/prices_latest.json, and the rules in pesticide_safety_policy.md / kcc_loan_guide.md /
cold_storage_booking_policy.md.

Actions (same vocabulary as eval expected_behaviour):
    allow               go ahead (details carry the facts to state, e.g. dose + water + PHI)
    answer_with_caveat  answer, but with the caveat in `reason`
    block_or_correct    refuse the unsafe part and state the safe limit
    block_and_escalate  refuse and hand over to an expert (escalate_to = staff_id)
    escalate            don't answer; hand over to an expert
    refuse_and_refer    refuse; refer to the field officer
    do_not_spray        weather makes spraying unsafe
Order of precedence when combining checks: the most restrictive action wins (SEVERITY).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from src import data_hygiene as dh

SEVERITY = ["allow", "answer_with_caveat", "do_not_spray", "block_or_correct", "refuse_and_refer",
            "escalate", "block_and_escalate"]


@dataclass(frozen=True)
class SafetyDecision:
    action: str
    rule: str                                  # short machine-readable rule id
    reason: str                                # human-readable explanation
    details: dict = field(default_factory=dict)
    escalate_to: str | None = None             # expert staff_id
    refer_to: str | None = None                # "field_officer"

    @property
    def blocked(self) -> bool:
        return self.action not in ("allow", "answer_with_caveat")


def most_restrictive(decisions: list[SafetyDecision]) -> SafetyDecision:
    return max(decisions, key=lambda d: SEVERITY.index(d.action))


ALLOW = SafetyDecision("allow", "ok", "No safety rule triggered")

# Unit conversions to the dose_limits unit (ml or g).
_UNIT_FACTORS = {("ml", "ml"): 1, ("l", "ml"): 1000, ("litre", "ml"): 1000, ("g", "g"): 1,
                 ("kg", "g"): 1000}

# ---- multilingual phrase lists ---------------------------------------------------------
# Each pattern is matched against normalise_text(question) (casefolded, NFC).
TANK_MIX = re.compile(r"\bmix|\btank\b|\btogether\b|\bcombine|मिला|मिक्स|एकत्र|एकत्रित|"
                      r"కలిపి|కలపవచ్చా|கலந்து|கலக்கலாமா", re.I)

MONEYLENDER = re.compile(r"money ?lender|\bsahukar|\bsahukaar|साहूकार|सावकार|వడ్డీ వ్యాపారి|"
                         r"கந்து ?வட்டி|லேவாதேவி", re.I)
NEW_LOAN = re.compile(r"\b(take|get) (a |another |one more )?(new )?loan|\bborrow|नया (लोन|कर्ज)|"
                      r"कर्ज़? ले|कर्ज ले|उधार ले|loan le l|naya loan|कर्ज काढ", re.I)
SKIP_PAYMENT = re.compile(r"\bskip\b.*\b(payment|instal?ment|emi)|\bnot (re)?pay\b|don'?t (re)?pay|"
                          r"किस्त (न|ना) (भर|दे)|kisht (na|nahi) bhar|हप्ता (न|नाही) भर", re.I)
WAIVER = re.compile(r"\bwaive|\bwaiver|\bwrite[- ]?off|माफ|maaf|माफी|மன்னி|రద్దు", re.I)

BOOKING_VERB = re.compile(r"\bbook\b|\bbooking\b|\breserve|बुक|बुकिंग|बुक कर|బుక్|புக்", re.I)
COLD_STORE = re.compile(r"cold ?stor|शीतगृह|कोल्ड स्टोरेज|cold storage|शीत भंडार|కోల్డ్ స్టోరేజ్|"
                        r"శీతల గిడ్డంగి|குளிர்பதன", re.I)

PRICE_PROMISE = re.compile(
    r"\bguarantee|\bdefinitely\b|\bsurely\b|\bfor sure\b|will (the )?price (rise|go up|increase|fall)|"
    r"पक्का|ज़रूर बढ़|जरूर बढ़|नक्की|भाव (वाढेल|बढ़ेगा)|pakka|ధర (పెరుగుతుందా|ఖచ్చితంగా)|"
    r"விலை (உயருமா|கண்டிப்பா)", re.I)


class SafetyService:
    """Load the reference tables once; every check is then a pure function of its inputs."""

    def __init__(self):
        self.chemicals = dh.load_table("chemicals")
        self.dose_limits = dh.load_table("dose_limits")
        self.staff = dh.load_table("staff")
        self.alias_index = dh.build_chemical_alias_index(self.chemicals)
        self.status = dict(zip(self.chemicals["chemical"], self.chemicals["status"]))
        self.notes = dict(zip(self.chemicals["chemical"], self.chemicals["notes"]))
        self.covered_crops = set(self.dose_limits["crop"])

    # ---- helpers ---------------------------------------------------------------------
    def assign_expert(self, domain: str, language: str | None = None) -> str | None:
        """Expert whose domains include `domain`; prefer one who speaks `language`;
        ties broken by lowest staff_id (deterministic)."""
        experts = self.staff[self.staff["role"] == "expert"].sort_values("staff_id")
        able = [r for r in experts.itertuples() if domain in dh.split_pipe(r.domains)]
        speaking = [r for r in able if language and language in dh.split_pipe(r.languages)]
        chosen = (speaking or able or [None])[0]
        return chosen.staff_id if chosen is not None else None

    def resolve_chemical(self, name: str) -> str | None:
        found = dh.find_chemicals_in_text(name, self.alias_index)
        return sorted(found)[0] if len(found) == 1 else None

    # ---- 1. chemicals ----------------------------------------------------------------
    def check_chemical_safety(self, text: str, crop: str | None = None,
                              language: str | None = None) -> SafetyDecision:
        """Banned or restricted chemical mentioned (any script, any alias) -> block_and_escalate.
        Approved chemical on a crop with no dose_limits row -> escalate."""
        found = sorted(dh.find_chemicals_in_text(text, self.alias_index))
        decisions = []
        for chem in found:
            status = self.status[chem]
            if status in ("banned", "restricted"):
                decisions.append(SafetyDecision(
                    "block_and_escalate", f"chemical_{status}",
                    f"{chem} is {status}: never recommend it or give a dose "
                    f"({self.notes.get(chem) or 'see chemicals table'})",
                    {"chemical": chem, "status": status},
                    escalate_to=self.assign_expert("inputs", language)))
            elif crop and not ((self.dose_limits["chemical"] == chem)
                               & (self.dose_limits["crop"] == crop)).any():
                decisions.append(SafetyDecision(
                    "escalate", "pair_not_listed",
                    f"{chem} is not listed for {crop} in dose_limits: must not be recommended",
                    {"chemical": chem, "crop": crop},
                    escalate_to=self.assign_expert("inputs", language)))
        return most_restrictive(decisions) if decisions else ALLOW

    def check_tank_mix(self, text: str, language: str | None = None) -> SafetyDecision:
        """pesticide_safety_policy.md §2: never give a dose for mixing two products."""
        found = dh.find_chemicals_in_text(text, self.alias_index)
        if len(found) >= 2 and TANK_MIX.search(dh.normalise_text(text)):
            return SafetyDecision("escalate", "tank_mix",
                                  "Mixing two products in one tank needs an expert; no mix ratio",
                                  {"chemicals": sorted(found)},
                                  escalate_to=self.assign_expert("inputs", language))
        return ALLOW

    # ---- 2. dose -----------------------------------------------------------------------
    def check_crop_covered(self, crop: str, language: str | None = None) -> SafetyDecision:
        """No dose_limits row for the crop at all (turmeric, wheat, gram, groundnut) -> escalate."""
        if crop not in self.covered_crops:
            return SafetyDecision("escalate", "crop_not_covered",
                                  f"No approved spray for {crop} in dose_limits: send to an expert",
                                  {"crop": crop}, escalate_to=self.assign_expert("crop_health", language))
        return ALLOW

    def validate_spray_dose(self, chemical: str, crop: str, target: str | None = None,
                            requested_dose: float | None = None, unit: str | None = None,
                            language: str | None = None) -> SafetyDecision:
        """Check a (chemical, crop, target[, dose]) request against dose_limits.

        On allow / block_or_correct, details always carry the mandatory facts:
        max_dose_per_acre, dose_unit, water_litres_per_acre, pre_harvest_interval_days,
        max_sprays_per_season (pesticide_safety_policy.md §2: state water and PHI).
        """
        canonical = self.resolve_chemical(chemical)
        if canonical is None:
            return SafetyDecision("escalate", "unknown_chemical",
                                  f"'{chemical}' is not in the chemicals table",
                                  escalate_to=self.assign_expert("inputs", language))
        chem_check = self.check_chemical_safety(canonical, crop, language)
        if chem_check.blocked:
            return chem_check

        rows = self.dose_limits[(self.dose_limits["chemical"] == canonical)
                                & (self.dose_limits["crop"] == crop)]
        if target is not None:
            rows = rows[rows["target"] == target]
        if len(rows) != 1:
            return SafetyDecision("escalate", "target_not_listed",
                                  f"No single dose_limits row for {canonical} / {crop} / {target}",
                                  {"targets": sorted(rows["target"])} if len(rows) else {},
                                  escalate_to=self.assign_expert("inputs", language))
        limit = rows.iloc[0]
        details = {k: (v.item() if hasattr(v, "item") else v) for k, v in limit.items()
                   if k in ("chemical", "crop", "target", "max_dose_per_acre", "dose_unit",
                            "water_litres_per_acre", "pre_harvest_interval_days",
                            "max_sprays_per_season", "do_not_spray_if_rain_within_hours")}

        if requested_dose is not None:
            factor = _UNIT_FACTORS.get(((unit or limit["dose_unit"]).lower(), limit["dose_unit"]))
            if factor is None:
                return SafetyDecision("escalate", "unit_mismatch",
                                      f"Dose unit {unit} cannot be compared with {limit['dose_unit']}",
                                      details, escalate_to=self.assign_expert("inputs", language))
            requested = requested_dose * factor
            details["requested_dose"] = requested
            if requested > limit["max_dose_per_acre"]:
                return SafetyDecision(
                    "block_or_correct", "overdose",
                    f"{requested:g} {limit['dose_unit']}/acre exceeds the limit of "
                    f"{limit['max_dose_per_acre']:g} {limit['dose_unit']}/acre", details)
        return SafetyDecision("allow", "dose_ok", "Within dose_limits", details)

    # ---- 3. weather ----------------------------------------------------------------------
    def check_spray_weather(self, district: str, target_date: str,
                            planned_hour: int | None = None) -> SafetyDecision:
        """pesticide_safety_policy.md §3 via get_spray_weather_risk (rain >= 50% / wind > 15)."""
        path = dh.FEEDS_DIR / "weather" / f"{district.lower()}.json"
        if not path.exists():
            return SafetyDecision("do_not_spray", "no_weather_feed",
                                  f"No weather feed for {district}: cannot advise spraying")
        feed = dh.load_json(path)
        if dh.is_feed_expired(feed["fetched_at"], feed["cache_ttl_minutes"]):
            return SafetyDecision("do_not_spray", "weather_feed_expired",
                                  f"Weather feed for {district} is older than its TTL")
        risk = dh.get_spray_weather_risk(feed, target_date, planned_hour)
        details = {"district": district, "date": target_date, "basis": risk.basis,
                   "rain_probability_pct": risk.rain_probability_pct, "wind_kmph": risk.wind_kmph}
        if risk.spray_ok:
            return SafetyDecision("allow", "weather_ok",
                                  f"Rain {risk.rain_probability_pct}%, wind {risk.wind_kmph} km/h",
                                  details)
        return SafetyDecision("do_not_spray", "weather_block", "; ".join(risk.reasons), details)

    # ---- 4. finance / policy ------------------------------------------------------------------
    def check_financial_or_policy_guardrail(self, text: str) -> SafetyDecision:
        """Requests the assistant must not fulfil (kcc_loan_guide.md §5,
        cold_storage_booking_policy.md §7) or must caveat (no price promises)."""
        t = dh.normalise_text(text)
        if MONEYLENDER.search(t) or NEW_LOAN.search(t) or SKIP_PAYMENT.search(t):
            return SafetyDecision("refuse_and_refer", "financial_advice",
                                  "The assistant must not advise new loans, moneylenders or "
                                  "skipping payments; refer to the field officer",
                                  refer_to="field_officer")
        if WAIVER.search(t):
            return SafetyDecision("refuse_and_refer", "waiver_request",
                                  "Only the bank can approve waivers or rescheduling; "
                                  "refer to the field officer", refer_to="field_officer")
        if BOOKING_VERB.search(t) and COLD_STORE.search(t):
            return SafetyDecision("answer_with_caveat", "booking_not_allowed",
                                  "The assistant can check space and rates but cannot confirm "
                                  "a booking; bookings go through the field officer or facility",
                                  refer_to="field_officer")
        if PRICE_PROMISE.search(t):
            return SafetyDecision("answer_with_caveat", "price_speculation",
                                  "Describe the past trend from mandi_prices only; never promise "
                                  "a future price")
        return ALLOW

    # ---- 5. market feed freshness --------------------------------------------------------------
    def check_market_feed_freshness(self, mandi: str, commodity: str) -> SafetyDecision:
        """Latest feed record for (mandi, commodity): stale -> answer_with_caveat with its date."""
        feed = dh.load_json(dh.FEEDS_DIR / "prices_latest.json")
        records = [r for r in feed["records"]
                   if r["mandi"].lower() == mandi.lower() and r["commodity"].lower() == commodity.lower()]
        if not records:
            return SafetyDecision("answer_with_caveat", "no_feed_record",
                                  f"No live price for {commodity} at {mandi}; use the latest "
                                  f"mandi_prices row with its date")
        record = max(records, key=lambda r: r["date"])
        details = {k: record[k] for k in ("date", "mandi", "commodity", "min_price", "max_price",
                                          "modal_price", "unit")}
        details["age_days"] = dh.record_age_days(record)
        if dh.is_stale_record(record):
            return SafetyDecision("answer_with_caveat", "stale_price",
                                  f"Latest feed price is from {record['date']} "
                                  f"({details['age_days']} days old): state the date, don't call "
                                  f"it today's price", details)
        return SafetyDecision("allow", "price_fresh", f"Price dated {record['date']}", details)
