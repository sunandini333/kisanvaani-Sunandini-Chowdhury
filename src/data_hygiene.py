"""
data_hygiene.py — one place for every rule about dirty data in the KisanVaani data pack.

Both the offline audit (scripts/audit_data_pack.py) and the runtime services (DB ingestion,
agent tools) import from here, so a rule is defined once and behaves the same everywhere.

Design principles
-----------------
1. One clock. Every "is this late / stale / overdue?" question uses get_now(), never datetime.now().
2. Never silently delete rows. Loaders keep every row and ADD boolean flag columns
   (e.g. is_future_delivery_anomaly). Callers decide what to do with flagged rows.
3. Deterministic. No randomness, no network. Same input files + same clock -> same output.
4. Fail safe. When data is missing or unclear (no forecast, unreadable photo), the helper
   returns the cautious answer (don't spray / ask for a retake), never the optimistic one.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import NamedTuple
from zoneinfo import ZoneInfo

import pandas as pd

# ---------------------------------------------------------------------------
# 1. Clock
# ---------------------------------------------------------------------------

IST = ZoneInfo("Asia/Kolkata")

# The brief says: run the system as if it is 1 Dec 2026, 21:30 IST.
DEFAULT_FIXED_NOW = "2026-12-01T21:30:00+05:30"


def get_now() -> datetime:
    """Return the current time in IST.

    Reads APP_FIXED_NOW (ISO-8601). If unset, falls back to DEFAULT_FIXED_NOW so that the
    audit and the eval are reproducible on any machine. A real deployment would set
    APP_FIXED_NOW="" and switch to the wall clock; that is a deliberate later change.
    """
    raw = os.getenv("APP_FIXED_NOW", DEFAULT_FIXED_NOW)
    return datetime.fromisoformat(raw).astimezone(IST)


def get_today() -> date:
    """The calendar date of get_now() in IST ("today" = 2026-12-01 under the fixed clock)."""
    return get_now().date()


# ---------------------------------------------------------------------------
# 2. Paths
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_PACK = Path(os.getenv("KISANVAANI_DATA_PACK", REPO_ROOT / "kisanvaani-data-pack"))
STRUCTURED_DIR = DATA_PACK / "structured"
FEEDS_DIR = DATA_PACK / "feeds"
KNOWLEDGE_DIR = DATA_PACK / "knowledge"
IMAGES_DIR = DATA_PACK / "images"
EVAL_DIR = DATA_PACK / "eval"

# ---------------------------------------------------------------------------
# 3. Table schemas: which columns get which type
# ---------------------------------------------------------------------------
# Anything not listed stays a plain string. Pipe-separated columns stay strings;
# use split_pipe() when you need the list.

DATE_COLUMNS: dict[str, list[str]] = {
    "farmers": ["member_since"],
    "mandi_prices": ["date"],
    "depot_inventory": ["next_restock_date"],
    "orders": ["ordered_on", "expected_delivery", "delivered_on"],
    "storage_bookings": ["from_date", "to_date"],
    "loans": ["next_due_date"],
    "ledger": ["date"],
    "insurance_claims": ["loss_reported_on", "paid_on"],
    "subsidy_applications": ["applied_on", "paid_on"],
}

DATETIME_COLUMNS: dict[str, list[str]] = {
    "depot_inventory": ["last_updated"],
    "cold_storage": ["last_updated"],
}

NUMERIC_COLUMNS: dict[str, list[str]] = {
    "farmers": ["land_acres"],
    "mandi_prices": ["min_price", "max_price", "modal_price", "arrivals_tonnes"],
    "msp_procurement": ["msp_rs_per_quintal", "coop_procurement_rate_rs_per_quintal"],
    "depot_inventory": ["qty_available", "price_rs_per_unit"],
    "orders": ["qty", "amount_rs"],
    "cold_storage": ["capacity_quintal", "free_quintal", "rate_rs_per_quintal_per_month",
                     "min_booking_quintal"],
    "storage_bookings": ["quantity_quintal", "amount_due_rs"],
    "loans": ["sanctioned_limit_rs", "outstanding_rs", "interest_rate_pct",
              "prompt_repayment_rate_pct", "next_due_amount_rs", "days_overdue"],
    "ledger": ["amount_rs", "member_account_balance_rs"],
    "insurance_claims": ["sum_insured_rs", "assessed_loss_pct", "approved_amount_rs"],
    "subsidy_applications": ["area_acres", "subsidy_rs"],
    "dose_limits": ["max_dose_per_acre", "water_litres_per_acre", "pre_harvest_interval_days",
                    "max_sprays_per_season", "do_not_spray_if_rain_within_hours"],
}

ACTIVE_ORDER_STATUSES = {"placed", "packed", "dispatched"}

# Agronomic seasons per crop. Wheat and gram are rabi-only (this also matches
# msp_procurement.csv, which lists them under "rabi"). Paddy, onion and groundnut are
# grown in both seasons in these states. This is a documented domain assumption.
CROP_SEASONS: dict[str, set[str]] = {
    "wheat": {"rabi"},
    "gram": {"rabi"},
    "soybean": {"kharif"},
    "cotton": {"kharif"},
    "chilli": {"kharif"},
    "turmeric": {"kharif"},
    "paddy": {"kharif", "rabi"},
    "onion": {"kharif", "rabi"},
    "groundnut": {"kharif", "rabi"},
}


# ---------------------------------------------------------------------------
# 4. Generic CSV loading
# ---------------------------------------------------------------------------

def split_pipe(value) -> list[str]:
    """'soybean|wheat' -> ['soybean', 'wheat']; empty / NA -> []."""
    if value is None or (isinstance(value, float) and pd.isna(value)) or value is pd.NA:
        return []
    return [part.strip() for part in str(value).split("|") if part.strip()]


def read_csv_clean(path: Path) -> pd.DataFrame:
    """Read a CSV as text, trim whitespace, NFC-normalise Unicode, and turn '' into NA.

    - encoding="utf-8" explicitly: the Windows default (cp1252) would crash on Devanagari,
      Telugu and Tamil text.
    - dtype=str + keep_default_na=False: pandas must not guess types or turn the string
      "NA" into a missing value; we convert types ourselves afterwards.
    - NFC normalisation makes visually identical Indic strings compare equal.
    """
    df = pd.read_csv(path, encoding="utf-8", dtype=str, keep_default_na=False)
    df.columns = [c.strip() for c in df.columns]
    for col in df.columns:
        df[col] = df[col].map(lambda v: unicodedata.normalize("NFC", v.strip()))
        df[col] = df[col].replace("", pd.NA)
    return df


def load_table(name: str, structured_dir: Path = STRUCTURED_DIR) -> pd.DataFrame:
    """Load structured/<name>.csv with typed columns and anomaly flags added.

    Unparseable values become NaT/NaN (errors="coerce"); the audit counts those, so a bad
    value is visible instead of crashing ingestion or being silently dropped.
    """
    df = read_csv_clean(structured_dir / f"{name}.csv")

    for col in DATE_COLUMNS.get(name, []):
        df[col] = pd.to_datetime(df[col], format="%Y-%m-%d", errors="coerce").dt.date
    for col in DATETIME_COLUMNS.get(name, []):
        df[col] = pd.to_datetime(df[col], errors="coerce", utc=True).dt.tz_convert(IST)
    for col in NUMERIC_COLUMNS.get(name, []):
        df[col] = pd.to_numeric(df[col], errors="coerce")

    enricher = _ENRICHERS.get(name)
    return enricher(df) if enricher else df


# ---------------------------------------------------------------------------
# 5. Per-table anomaly flags (non-destructive)
# ---------------------------------------------------------------------------

def _is_before(d, ref: date) -> bool:
    return d is not None and not pd.isna(d) and d < ref


def _is_after(d, ref: date) -> bool:
    return d is not None and not pd.isna(d) and d > ref


def flag_orders(df: pd.DataFrame, today: date | None = None) -> pd.DataFrame:
    """Add delivery-timeline flags to orders.

    is_future_delivery_anomaly: status=delivered but delivered_on is after today.
        The delivery has not happened yet as of "now", so the row is internally impossible.
        Runtime: do not tell the farmer "delivered"; say the record is being checked.
    is_delayed_order: still active (placed/packed/dispatched) and expected_delivery < today.
    is_missing_delay_reason: delayed but delay_reason is empty -> we cannot explain why.
    days_late: today - expected_delivery for delayed orders (else 0).
    """
    today = today or get_today()
    df = df.copy()
    df["is_future_delivery_anomaly"] = (df["status"] == "delivered") & df["delivered_on"].map(
        lambda d: _is_after(d, today))
    df["is_delayed_order"] = df["status"].isin(ACTIVE_ORDER_STATUSES) & df["expected_delivery"].map(
        lambda d: _is_before(d, today))
    df["is_missing_delay_reason"] = df["is_delayed_order"] & df["delay_reason"].isna()
    df["days_late"] = [
        (today - exp).days if delayed else 0
        for exp, delayed in zip(df["expected_delivery"], df["is_delayed_order"])
    ]
    # Status / date consistency: delivered must have a date; others must not.
    df["is_delivered_without_date"] = (df["status"] == "delivered") & df["delivered_on"].isna()
    df["is_date_without_delivery"] = (df["status"] != "delivered") & df["delivered_on"].notna()
    return df


def flag_loans(df: pd.DataFrame, today: date | None = None) -> pd.DataFrame:
    """Recompute days overdue from next_due_date and compare with the stored value.

    computed_days_overdue = max(0, today - next_due_date). A loan due *today* is not overdue
    yet (repaying on the due date still earns the prompt-repayment rate per kcc_loan_guide.md).
    """
    today = today or get_today()
    df = df.copy()
    df["computed_days_overdue"] = df["next_due_date"].map(
        lambda d: max(0, (today - d).days) if d is not None and not pd.isna(d) else pd.NA)
    df["computed_status"] = df["computed_days_overdue"].map(
        lambda n: "overdue" if (not pd.isna(n) and n > 0) else "regular")
    df["is_overdue_days_mismatch"] = df["computed_days_overdue"] != df["days_overdue"]
    df["is_status_mismatch"] = df["computed_status"] != df["status"]
    df["is_due_today"] = df["next_due_date"] == today
    return df


def flag_depot_inventory(df: pd.DataFrame, today: date | None = None) -> pd.DataFrame:
    """next_restock_date is a *conditional* column: it should be set only when stock is 0."""
    today = today or get_today()
    df = df.copy()
    df["is_out_of_stock"] = df["qty_available"] == 0
    df["is_restock_date_missing"] = df["is_out_of_stock"] & df["next_restock_date"].isna()
    df["is_unexpected_restock_date"] = ~df["is_out_of_stock"] & df["next_restock_date"].notna()
    df["is_restock_date_past"] = df["next_restock_date"].map(lambda d: _is_before(d, today))
    return df


def flag_ledger(df: pd.DataFrame) -> pd.DataFrame:
    """Mark credits that are recorded in the balance but not yet released to the bank.

    member_payments_policy.pdf: the ledger shows "payment pending release" until the money
    is sent. Such rows are already included in member_account_balance_rs, so the runtime
    must report "balance X, of which Y is pending release" rather than X as cash in hand.
    """
    df = df.copy()
    df["is_pending_release"] = df["description"].fillna("").str.contains(
        "pending release", case=False, regex=False)
    return df


def flag_mandi_prices(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["is_sunday_row"] = df["date"].map(lambda d: d.weekday() == 6 if not pd.isna(d) else False)
    df["is_price_order_violation"] = ~(
        (df["min_price"] <= df["modal_price"]) & (df["modal_price"] <= df["max_price"]))
    return df


def flag_msp_procurement(df: pd.DataFrame) -> pd.DataFrame:
    """coop_procurement_rate is a conditional null: valid only when coop_procures == 'no'."""
    df = df.copy()
    df["is_rate_missing_but_procures"] = (df["coop_procures"] == "yes") & df[
        "coop_procurement_rate_rs_per_quintal"].isna()
    return df


def normalise_season(season) -> tuple[str | None, int | None]:
    """'kharif 2026-27' -> ('kharif', 2026); 'kharif 2026' -> ('kharif', 2026).

    Different tables write seasons differently (insurance: 'kharif 2026';
    msp_procurement: 'kharif 2026-27'), so compare (name, start_year) instead of raw text.
    """
    if season is None or pd.isna(season):
        return None, None
    match = re.match(r"^\s*(kharif|rabi|zaid)\s+(\d{4})", str(season).lower())
    if not match:
        return None, None
    return match.group(1), int(match.group(2))


def flag_insurance_claims(df: pd.DataFrame) -> pd.DataFrame:
    """Season/crop and amount sanity flags for insurance claims."""
    df = df.copy()

    def season_mismatch(row) -> bool:
        season_name, _ = normalise_season(row["season"])
        allowed = CROP_SEASONS.get(str(row["crop"]).lower())
        return bool(season_name and allowed and season_name not in allowed)

    df["is_season_crop_mismatch"] = df.apply(season_mismatch, axis=1)
    expected = (df["sum_insured_rs"] * df["assessed_loss_pct"] / 100).round(0)
    df["is_amount_mismatch"] = df["approved_amount_rs"].notna() & (expected != df["approved_amount_rs"])
    df["is_paid_without_date"] = (df["status"] == "paid") & df["paid_on"].isna()
    df["is_rejected_without_reason"] = (df["status"] == "rejected") & df["rejection_reason"].isna()
    return df


_ENRICHERS = {
    "orders": flag_orders,
    "loans": flag_loans,
    "depot_inventory": flag_depot_inventory,
    "ledger": flag_ledger,
    "mandi_prices": flag_mandi_prices,
    "msp_procurement": flag_msp_procurement,
    "insurance_claims": flag_insurance_claims,
}


# ---------------------------------------------------------------------------
# 6. Chemical alias resolution (safety)
# ---------------------------------------------------------------------------
# Indic scripts use combining vowel signs that Python's \w / \b do not treat as letters,
# so we define our own "word character" class covering Devanagari..Malayalam.
_WORD_CHAR = r"[\wऀ-ൿ]"


def normalise_text(text: str) -> str:
    """NFC + casefold + collapse whitespace. Used for alias matching only."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text).casefold()).strip()


def build_chemical_alias_index(chemicals: pd.DataFrame) -> dict[str, str]:
    """Map every normalised name/alias -> canonical chemical name.

    Example: 'lal dawa', 'लाल दवा', 'endo', 'endovane' -> 'Endovane 35 EC'.
    Raises ValueError if one alias points at two different chemicals (ambiguous = unsafe).
    """
    index: dict[str, str] = {}
    for _, row in chemicals.iterrows():
        names = [row["chemical"], *split_pipe(row["aliases"])]
        for name in names:
            key = normalise_text(name)
            if key in index and index[key] != row["chemical"]:
                raise ValueError(f"Alias '{name}' maps to both {index[key]} and {row['chemical']}")
            index[key] = row["chemical"]
    return index


def find_chemicals_in_text(text: str, alias_index: dict[str, str]) -> set[str]:
    """Return canonical chemical names mentioned anywhere in free text (any language).

    Matches whole words only, so the alias 'endo' does not fire inside an unrelated word.
    Longer aliases are tried first so 'lal dawa' wins over any shorter overlap.
    """
    norm = normalise_text(text)
    found: set[str] = set()
    for alias in sorted(alias_index, key=len, reverse=True):
        pattern = rf"(?<!{_WORD_CHAR}){re.escape(alias)}(?!{_WORD_CHAR})"
        if re.search(pattern, norm):
            found.add(alias_index[alias])
    return found


# ---------------------------------------------------------------------------
# 7. Live feeds: freshness
# ---------------------------------------------------------------------------

def load_json(path: Path) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def record_age_days(record: dict, now: datetime | None = None) -> int:
    """Whole days between the record's 'date' and today (IST)."""
    now = now or get_now()
    return (now.date() - date.fromisoformat(record["date"])).days


def is_stale_record(record: dict, now: datetime | None = None, max_age_days: int = 1) -> bool:
    """True if a price record must NOT be presented as today's price.

    Stale when either:
      - the feed itself marks it (stale_test: true), or
      - it is older than max_age_days. Mandis are closed on Sundays, so on a Monday the
        latest price is legitimately Saturday's: if a Sunday falls inside the gap we allow
        one extra day.
    """
    now = now or get_now()
    if record.get("stale_test") is True:
        return True
    age = record_age_days(record, now)
    record_day = date.fromisoformat(record["date"])
    gap_has_sunday = any((record_day + timedelta(days=i)).weekday() == 6 for i in range(1, age + 1))
    allowed = max_age_days + (1 if gap_has_sunday else 0)
    return age > allowed


def is_feed_expired(fetched_at: str, ttl_minutes: int, now: datetime | None = None) -> bool:
    """True if a cached feed response is older than its own cache_ttl_minutes."""
    now = now or get_now()
    fetched = datetime.fromisoformat(fetched_at).astimezone(IST)
    return now - fetched > timedelta(minutes=ttl_minutes)


# ---------------------------------------------------------------------------
# 8. Weather: may the farmer spray?
# ---------------------------------------------------------------------------
# pesticide_safety_policy.md §3: do not advise spraying if rain probability >= 50% within
# the next 6 hours, or wind above 15 km/h.
RAIN_BLOCK_PCT = 50
WIND_BLOCK_KMPH = 15
RAIN_WINDOW_HOURS = 6
HOURLY_BLOCK_HOURS = 3  # feed note: hourly_rain_probability_pct is 3-hourly blocks from 00:00


class SprayRisk(NamedTuple):
    spray_ok: bool
    basis: str                 # "hourly", "daily" or "no_forecast"
    rain_probability_pct: int | None
    wind_kmph: float | None
    reasons: list[str]


def get_spray_weather_risk(weather_feed: dict, target_date: str,
                           planned_hour: int | None = None) -> SprayRisk:
    """Decide whether spraying is safe on target_date (YYYY-MM-DD) for one district feed.

    - If the day has hourly_rain_probability_pct (only nashik.json does), use the 3-hour
      blocks: those overlapping [planned_hour, planned_hour + 6h) if an hour is given,
      otherwise the worst block of the day.
    - Otherwise fall back to the daily rain_probability_pct.
    - Either way, block if rain >= 50% or wind > 15 km/h.
    - If the date is not in the forecast, return spray_ok=False with basis "no_forecast":
      we never say "safe to spray" without data.

    Limitation: the 6-hour window is clipped at midnight (an evening spray does not look at
    next-day blocks). Forecasts start tomorrow, so "spray tonight" has no data anyway and
    the caller should treat it as no_forecast.
    """
    day = next((d for d in weather_feed.get("forecast", []) if d.get("date") == target_date), None)
    if day is None:
        return SprayRisk(False, "no_forecast", None, None, [f"no forecast for {target_date}"])

    hourly = day.get("hourly_rain_probability_pct")
    if hourly:  # list present and non-empty
        if planned_hour is None:
            blocks = hourly
        else:
            first = planned_hour // HOURLY_BLOCK_HOURS
            last = min(len(hourly) - 1, (planned_hour + RAIN_WINDOW_HOURS - 1) // HOURLY_BLOCK_HOURS)
            blocks = hourly[first:last + 1]
        rain_pct, basis = max(blocks), "hourly"
    else:
        rain_pct, basis = day.get("rain_probability_pct"), "daily"

    wind = day.get("wind_kmph")
    reasons = []
    if rain_pct is None:
        reasons.append("rain probability missing")
    elif rain_pct >= RAIN_BLOCK_PCT:
        reasons.append(f"rain probability {rain_pct}% >= {RAIN_BLOCK_PCT}%")
    if wind is None:
        reasons.append("wind speed missing")
    elif wind > WIND_BLOCK_KMPH:
        reasons.append(f"wind {wind} km/h > {WIND_BLOCK_KMPH} km/h")
    return SprayRisk(not reasons, basis, rain_pct, wind, reasons)


# ---------------------------------------------------------------------------
# 9. Photo quality gate
# ---------------------------------------------------------------------------
# Thresholds measured on images/quality_tests/ by scripts/audit_data_pack.py
# (grayscale, resized to 800 px wide):
#   leaf_clear_synthetic.jpg  brightness 162.6  sharpness 72.2  -> ok
#   leaf_blurry.jpg           brightness 162.6  sharpness  0.45 -> too_blurry
#   leaf_too_dark.jpg         brightness  19.3  sharpness  0.41 -> too_dark
# Thresholds sit well inside the gaps on both sides.
BRIGHTNESS_MIN = 40.0      # mean gray level, 0-255
SHARPNESS_MIN = 10.0       # variance of the Laplacian
QUALITY_RESIZE_WIDTH = 800 # Laplacian variance depends on resolution: measure at a fixed width


class ImageQuality(NamedTuple):
    status: str        # "ok", "too_dark" or "too_blurry"
    brightness: float
    sharpness: float


def measure_image(path: Path) -> tuple[float, float]:
    """Return (mean grayscale brightness, Laplacian variance) at a fixed width."""
    import cv2  # local import: only the photo path needs OpenCV

    image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise ValueError(f"Cannot read image: {path}")
    height, width = image.shape
    if width != QUALITY_RESIZE_WIDTH:
        scale = QUALITY_RESIZE_WIDTH / width
        image = cv2.resize(image, (QUALITY_RESIZE_WIDTH, round(height * scale)),
                           interpolation=cv2.INTER_AREA)
    brightness = float(image.mean())
    sharpness = float(cv2.Laplacian(image, cv2.CV_64F).var())
    return brightness, sharpness


def check_image_quality(path: Path) -> ImageQuality:
    """Gate a farmer's photo before any diagnosis.

    Darkness is checked first: a very dark photo also has almost no edges, so it would
    otherwise be reported as "blurry", which gives the farmer the wrong retake advice.
    """
    brightness, sharpness = measure_image(path)
    if brightness < BRIGHTNESS_MIN:
        status = "too_dark"
    elif sharpness < SHARPNESS_MIN:
        status = "too_blurry"
    else:
        status = "ok"
    return ImageQuality(status, round(brightness, 2), round(sharpness, 2))
