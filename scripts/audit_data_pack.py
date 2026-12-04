"""
audit_data_pack.py — inspect every file in kisanvaani-data-pack/ before we trust it.

Run from the repo root:
    python scripts/audit_data_pack.py

What it does
------------
Runs five groups of checks against the fixed clock (APP_FIXED_NOW, default
2026-12-01T21:30:00+05:30):
    1. structured/*.csv     row counts, nulls, dates vs "now", cross-table reconciliation
    2. knowledge/**         manifest consistency, text extractability (OCR need), versions, gaps
    3. feeds/**             timestamps, TTLs, stale records, weather spray blockers
    4. images/quality_tests brightness + sharpness -> photo gate thresholds
    5. eval/                encoding, language mix, traceability of expected numbers

Output
------
- A readable report on the console (UTF-8, so Indic text prints on Windows too).
- reports/audit_report.json with every finding, for DATA_QUALITY.md to cite.

Severity levels
---------------
    ISSUE  the data is wrong or internally inconsistent; the system must handle it
    WARN   the data is valid but needs special handling (conditional nulls, gaps, OCR)
    OK     a check passed; recorded so the report shows what was verified

The script is read-only and deterministic: same files + same clock = same report.
"""

from __future__ import annotations

import csv
import json
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pandas as pd

# Make `src` importable when run as `python scripts/audit_data_pack.py`.
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from src import data_hygiene as dh  # noqa: E402

REPORT_PATH = REPO_ROOT / "reports" / "audit_report.json"

# Row counts stated in kisanvaani-data-pack/README.md. Tables the README does not size are
# reported but not compared. mandi_prices is "about 360", so we allow a tolerance.
README_ROW_EXPECTATIONS = {
    "farmers": (40, 0),
    "staff": (14, 0),
    "mandi_prices": (360, 10),
}
README_EVAL_ROWS = 54
README_DOC_COUNT = 12
MIN_EVAL_PER_LANGUAGE = 10        # brief: extend to at least 10 questions per language
MIN_VOICE_PER_LANGUAGE = 5        # brief: at least 5 voice questions per language


# ---------------------------------------------------------------------------
# Finding collection
# ---------------------------------------------------------------------------

@dataclass
class Finding:
    section: str
    check: str
    severity: str          # "ISSUE", "WARN" or "OK"
    file: str
    message: str
    ids: list[str] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.ids)


class Audit:
    def __init__(self) -> None:
        self.findings: list[Finding] = []
        self.metrics: dict[str, dict] = {}   # extra numbers (image stats, counts) for the report

    def add(self, section: str, check: str, severity: str, file: str, message: str,
            ids=None) -> None:
        ids = sorted({str(i) for i in (ids if ids is not None else [])})
        self.findings.append(Finding(section, check, severity, file, message, ids))

    def expect_none(self, section: str, check: str, file: str, ids, issue_msg: str,
                    ok_msg: str, severity: str = "ISSUE") -> None:
        """Common pattern: ids is the list of offending rows; empty list means the check passed."""
        ids = list(ids)
        if ids:
            self.add(section, check, severity, file, f"{issue_msg} ({len(ids)})", ids)
        else:
            self.add(section, check, "OK", file, ok_msg)


def ids_where(df: pd.DataFrame, mask, id_col: str) -> list[str]:
    return df.loc[mask, id_col].astype(str).tolist()


# ---------------------------------------------------------------------------
# 1. Structured tables
# ---------------------------------------------------------------------------

def audit_structured(audit: Audit) -> dict[str, pd.DataFrame]:
    S = "structured"
    today = dh.get_today()
    names = sorted(p.stem for p in dh.STRUCTURED_DIR.glob("*.csv"))
    tables = {name: dh.load_table(name) for name in names}

    # --- Row counts and null profile for every table --------------------------------
    counts = {}
    for name, df in tables.items():
        nulls = {c: int(df[c].isna().sum()) for c in df.columns if df[c].isna().any()}
        counts[name] = {"rows": len(df), "columns": len(df.columns), "null_cells": nulls}
    audit.metrics["structured_tables"] = counts
    audit.add(S, "table_inventory", "OK", "structured/",
              f"{len(tables)} CSV files loaded as UTF-8: "
              + ", ".join(f"{n}={c['rows']}" for n, c in counts.items()))

    for name, (expected, tolerance) in README_ROW_EXPECTATIONS.items():
        actual = len(tables[name])
        ok = abs(actual - expected) <= tolerance
        audit.add(S, "row_count_vs_readme", "OK" if ok else "ISSUE", f"{name}.csv",
                  f"README says {'about ' if tolerance else ''}{expected} rows; file has {actual}")

    # --- staff ---------------------------------------------------------------------
    staff = tables["staff"]
    audit.add(S, "staff_roles", "OK", "staff.csv",
              "roles: " + ", ".join(f"{k}={v}" for k, v in sorted(staff["role"].value_counts().items())))

    # --- farmers -------------------------------------------------------------------
    farmers = tables["farmers"]
    officers = staff.set_index("staff_id")
    bad_officer = [
        r.farmer_id for r in farmers.itertuples()
        if r.field_officer_id not in officers.index
        or officers.loc[r.field_officer_id, "district"] != r.district
    ]
    audit.expect_none(S, "farmer_field_officer_district", "farmers.csv", bad_officer,
                      "Farmers whose field officer is missing or in another district",
                      "Every farmer's field_officer_id exists and covers the farmer's district")

    # Land category: marginal <= 1 ha (2.47 ac), small <= 2 ha (4.94 ac), other above.
    def expected_category(acres: float) -> str:
        return "marginal" if acres <= 2.5 else "small" if acres <= 5.0 else "other"
    bad_cat = [r.farmer_id for r in farmers.itertuples() if expected_category(r.land_acres) != r.category]
    audit.expect_none(S, "farmer_category_vs_land", "farmers.csv", bad_cat,
                      "category does not match land_acres",
                      "category matches land_acres for all farmers (marginal<=2.5, small<=5 acres)")

    state_lang = {"Madhya Pradesh": "hi", "Maharashtra": "mr", "Telangana": "te", "Tamil Nadu": "ta"}
    off_lang = [f"{r.farmer_id}:{r.preferred_language}@{r.state}" for r in farmers.itertuples()
                if r.preferred_language not in (state_lang[r.state], "en")]
    if off_lang:
        audit.add(S, "farmer_language_vs_state", "WARN", "farmers.csv",
                  "preferred_language differs from the state language (valid, but the reply "
                  "language must follow the profile/utterance, not the district)", off_lang)
    audit.expect_none(S, "farmer_phone_unique", "farmers.csv",
                      farmers.loc[farmers["phone"].duplicated(), "farmer_id"],
                      "Duplicate phone numbers", "Phone numbers are unique (PII: mask in logs)")

    # --- orders --------------------------------------------------------------------
    orders = tables["orders"]
    audit.expect_none(S, "orders_future_delivery", "orders.csv",
                      ids_where(orders, orders["is_future_delivery_anomaly"], "order_id"),
                      f"status=delivered but delivered_on is after today {today}",
                      "No delivered orders dated in the future")

    delayed = orders[orders["is_delayed_order"]]
    audit.add(S, "orders_delayed_active", "ISSUE" if len(delayed) else "OK", "orders.csv",
              f"Active orders (placed/packed/dispatched) past expected_delivery: {len(delayed)}; "
              f"days late min={delayed['days_late'].min() if len(delayed) else 0} "
              f"max={delayed['days_late'].max() if len(delayed) else 0}; "
              f"by status {dict(sorted(Counter(delayed['status']).items()))}",
              delayed["order_id"])
    audit.expect_none(S, "orders_delay_reason_missing", "orders.csv",
                      ids_where(orders, orders["is_missing_delay_reason"], "order_id"),
                      "Delayed active orders with empty delay_reason",
                      "Every delayed order has a delay_reason")
    with_reason = orders[orders["delay_reason"].notna()]
    audit.add(S, "orders_delay_reason_present", "OK", "orders.csv",
              f"Rows with a delay_reason: {len(with_reason)} -> "
              + "; ".join(f"{r.order_id}: {r.delay_reason}" for r in with_reason.itertuples()))
    due_today = orders[orders["status"].isin(dh.ACTIVE_ORDER_STATUSES)
                       & (orders["expected_delivery"] == today)]
    if len(due_today):
        audit.add(S, "orders_due_today", "WARN", "orders.csv",
                  "Active orders expected today (not yet late at 21:30, but delivery is unconfirmed)",
                  due_today["order_id"])
    audit.expect_none(S, "orders_status_date_consistency", "orders.csv",
                      ids_where(orders, orders["is_delivered_without_date"]
                                | orders["is_date_without_delivery"], "order_id"),
                      "delivered_on missing for delivered rows or present for undelivered rows",
                      "delivered_on is set exactly for delivered orders")
    nonseq = [o for o in orders["order_id"] if not re.fullmatch(r"O000\d\d", o)]
    if nonseq:
        audit.add(S, "orders_id_series", "WARN", "orders.csv",
                  "Order IDs outside the O000xx series (hand-added scenario rows; keep, but "
                  "never infer order age from the ID)", nonseq)

    # Amount = qty x depot price; depot is in the farmer's district.
    inv = tables["depot_inventory"]
    merged = orders.merge(inv[["depot_id", "item_id", "price_rs_per_unit"]],
                          on=["depot_id", "item_id"], how="left")
    bad_amount = ids_where(merged, merged["qty"] * merged["price_rs_per_unit"] != merged["amount_rs"],
                           "order_id")
    audit.expect_none(S, "orders_amount_vs_price", "orders.csv + depot_inventory.csv", bad_amount,
                      "amount_rs != qty x current depot price",
                      "amount_rs = qty x price_rs_per_unit for all orders")
    depots = tables["depots"].set_index("depot_id")
    fd = orders.merge(farmers[["farmer_id", "district", "land_acres"]], on="farmer_id", how="left")
    wrong_depot = [r.order_id for r in fd.itertuples() if depots.loc[r.depot_id, "district"] != r.district]
    audit.expect_none(S, "orders_depot_district", "orders.csv + depots.csv", wrong_depot,
                      "Orders placed at a depot outside the farmer's district",
                      "Every order uses the depot of the farmer's district")

    # input_ordering_policy.docx §5: Urea <= 10 bags/acre, DAP <= 4 bags/acre per season.
    limits = {"I01": 10, "I02": 4}
    live = fd[(fd["status"] != "cancelled") & fd["item_id"].isin(limits)]
    over = []
    for (fid, item), grp in live.groupby(["farmer_id", "item_id"]):
        cap = limits[item] * grp["land_acres"].iloc[0]
        if grp["qty"].sum() > cap:
            over.append(f"{fid}:{item} {int(grp['qty'].sum())}>{cap:g}")
    audit.expect_none(S, "orders_stock_limit_policy", "orders.csv + input_ordering_policy.docx", over,
                      "Urea/DAP quantity above the per-acre policy limit",
                      "Urea/DAP order quantities are within policy limits (10 / 4 bags per acre)",
                      severity="WARN")

    # --- depot_inventory -------------------------------------------------------------
    oos = inv[inv["is_out_of_stock"]]
    audit.add(S, "inventory_out_of_stock", "WARN", "depot_inventory.csv",
              f"{len(oos)} out-of-stock rows; next_restock_date is a conditional null "
              f"(filled only when qty=0): "
              + ", ".join(f"{r.depot_id}/{r.item_id}->{r.next_restock_date}" for r in oos.itertuples()),
              [f"{r.depot_id}/{r.item_id}" for r in oos.itertuples()])
    audit.expect_none(S, "inventory_restock_rule", "depot_inventory.csv",
                      [f"{r.depot_id}/{r.item_id}" for r in inv[inv["is_restock_date_missing"]
                                                                  | inv["is_unexpected_restock_date"]
                                                                  | inv["is_restock_date_past"]].itertuples()],
                      "Restock date missing for qty=0, present for qty>0, or already past",
                      f"next_restock_date set iff qty=0 and all dates are after {today}")
    per_depot = inv.groupby("depot_id").size()
    missing_items = sorted(set(inv["item_id"]) - set(inv.loc[inv["depot_id"] == per_depot.idxmax(), "item_id"]))
    audit.add(S, "inventory_shape", "OK", "depot_inventory.csv",
              f"{len(inv)} rows = {inv['depot_id'].nunique()} depots x {inv['item_id'].nunique()} items; "
              f"duplicates={int(inv.duplicated(['depot_id', 'item_id']).sum())}; "
              f"last_updated values={sorted(set(inv['last_updated'].astype(str)))}"
              + (f"; items missing at some depot: {missing_items}" if missing_items else ""))

    # --- ledger --------------------------------------------------------------------
    ledger = tables["ledger"]
    bad_balance = []
    for _, grp in ledger.groupby("farmer_id", sort=False):
        running = grp["amount_rs"].cumsum()
        bad_balance += grp.loc[running != grp["member_account_balance_rs"], "txn_id"].tolist()
    audit.expect_none(S, "ledger_running_balance", "ledger.csv", bad_balance,
                      "member_account_balance_rs is not the running sum of amount_rs",
                      f"Running balance reconciles for all {len(ledger)} transactions "
                      f"({ledger['farmer_id'].nunique()} farmers, no opening-balance rows)")
    sign_bad = ids_where(ledger, ((ledger["type"].isin(["input_purchase", "loan_repayment"]))
                                  & (ledger["amount_rs"] > 0))
                         | ((ledger["type"].isin(["produce_payment", "subsidy_credit"]))
                            & (ledger["amount_rs"] < 0)), "txn_id")
    audit.expect_none(S, "ledger_sign_by_type", "ledger.csv", sign_bad,
                      "amount sign contradicts transaction type",
                      "Debits are negative and credits positive for every transaction type")
    future_txn = ids_where(ledger, ledger["date"].map(lambda d: d > today), "txn_id")
    audit.expect_none(S, "ledger_future_dates", "ledger.csv", future_txn,
                      "Ledger rows dated after today", f"No ledger rows after {today}")
    final_bal = ledger.groupby("farmer_id")["member_account_balance_rs"].last()
    negative = final_bal[final_bal < 0]
    audit.add(S, "ledger_negative_balance", "WARN", "ledger.csv",
              f"{len(negative)} farmers end with a negative member balance (the ledger has no "
              f"opening balance; a negative figure means net dues, not an error)",
              negative.index.tolist())
    pending = ledger[ledger["is_pending_release"]]
    audit.add(S, "ledger_pending_release", "WARN", "ledger.csv",
              "Credits marked 'payment pending release' are already inside the running balance; "
              "report them separately: "
              + "; ".join(f"{r.txn_id} {r.farmer_id} Rs {r.amount_rs:g}" for r in pending.itertuples()),
              pending["txn_id"])
    ip = ledger[ledger["type"] == "input_purchase"]
    audit.add(S, "ledger_reference_nulls", "WARN", "ledger.csv",
              f"reference is empty on {int(ledger['reference'].isna().sum())}/{len(ledger)} rows; "
              f"only {int(ip['reference'].notna().sum())}/{len(ip)} input_purchase rows cite an order "
              f"({', '.join(ip['reference'].dropna())}); "
              f"{int((ip['description'] == 'input purchase').sum())} input_purchase rows have the "
              f"generic description 'input purchase'")

    # Soybean procurement price in the ledger vs the cooperative rate table.
    msp = tables["msp_procurement"].set_index("commodity")
    rate_conflicts = []
    for r in ledger.itertuples():
        m = re.search(r"^(\w+) [\d.]+ q procured @ Rs (\d+)", str(r.description))
        if m and m.group(1).lower() in msp.index:
            table_rate = msp.loc[m.group(1).lower(), "coop_procurement_rate_rs_per_quintal"]
            if not pd.isna(table_rate) and float(m.group(2)) != table_rate:
                rate_conflicts.append(f"{r.txn_id}: @Rs {m.group(2)} vs table Rs {table_rate:g}")
    audit.expect_none(S, "ledger_rate_vs_msp_table", "ledger.csv + msp_procurement.csv", rate_conflicts,
                      "Procurement rate written in ledger description differs from "
                      "coop_procurement_rate_rs_per_quintal",
                      "Ledger procurement rates match msp_procurement.csv")

    # --- member_credit orders vs ledger -------------------------------------------
    mc = orders[(orders["payment_mode"] == "member_credit") & (orders["status"] != "cancelled")]
    refs = set(ledger["reference"].dropna())
    linked = mc[mc["order_id"].isin(refs)]["order_id"].tolist()
    # Fallback match: same farmer and exact debit amount, no reference.
    amount_match = []
    for r in mc[~mc["order_id"].isin(refs)].itertuples():
        hit = ip[(ip["farmer_id"] == r.farmer_id) & (ip["amount_rs"] == -r.amount_rs)]
        if len(hit):
            amount_match.append(r.order_id)
    unmatched = sorted(set(mc["order_id"]) - set(linked) - set(amount_match))
    audit.add(S, "member_credit_reconciliation", "ISSUE" if unmatched else "OK",
              "orders.csv + ledger.csv",
              f"{len(mc)} non-cancelled member_credit orders; linked by ledger.reference: "
              f"{len(linked)} ({', '.join(linked)}); matched by farmer+amount: {len(amount_match)}; "
              f"no ledger debit found: {len(unmatched)}", unmatched)
    cancelled_mc = orders[(orders["payment_mode"] == "member_credit") & (orders["status"] == "cancelled")]
    audit.add(S, "member_credit_cancelled", "OK", "orders.csv",
              f"{len(cancelled_mc)} cancelled member_credit orders (no debit expected)",
              cancelled_mc["order_id"])

    # --- loans ---------------------------------------------------------------------
    loans = tables["loans"]
    audit.expect_none(S, "loans_days_overdue", "loans.csv",
                      ids_where(loans, loans["is_overdue_days_mismatch"] | loans["is_status_mismatch"], "loan_id"),
                      f"days_overdue/status disagree with next_due_date vs {today}",
                      f"days_overdue and status recomputed from next_due_date vs {today} match "
                      f"for all {len(loans)} loans")
    overdue = loans[loans["status"] == "overdue"]
    audit.add(S, "loans_overdue_list", "OK", "loans.csv",
              f"{len(overdue)} overdue loans: "
              + ", ".join(f"{r.loan_id}({r.farmer_id}) {int(r.days_overdue)}d Rs {r.next_due_amount_rs:g}"
                          for r in overdue.itertuples()))
    edge = loans[loans["is_due_today"] | (loans["next_due_date"] == today + pd.Timedelta(days=1))]
    audit.add(S, "loans_due_edge", "WARN", "loans.csv",
              "Loans due today/tomorrow: status flips at midnight, so always compute from "
              "next_due_date, never trust the stored days_overdue: "
              + ", ".join(f"{r.loan_id} due {r.next_due_date}" for r in edge.itertuples()),
              edge["loan_id"])
    audit.expect_none(S, "loans_amount_sanity", "loans.csv",
                      ids_where(loans, (loans["outstanding_rs"] > loans["sanctioned_limit_rs"])
                                | (loans["next_due_amount_rs"] > loans["outstanding_rs"]), "loan_id"),
                      "outstanding > limit or next_due_amount > outstanding",
                      "outstanding <= sanctioned_limit and next_due_amount <= outstanding")
    no_loan = sorted(set(farmers["farmer_id"]) - set(loans["farmer_id"]))
    audit.add(S, "loans_coverage", "WARN", "loans.csv",
              f"{len(no_loan)} farmers have no loan row: answer 'no KCC loan on record', not an error",
              no_loan)

    # --- insurance_claims ----------------------------------------------------------
    claims = tables["insurance_claims"]
    mismatch = claims[claims["is_season_crop_mismatch"]]
    audit.expect_none(S, "claims_season_crop", "insurance_claims.csv",
                      [f"{r.claim_id}: {r.crop} in {r.season}" for r in mismatch.itertuples()],
                      "Crop is not grown in the claimed season (agronomic mismatch)",
                      "All claim crops fit their season")
    farmer_crops = {r.farmer_id: set(dh.split_pipe(r.crops)) for r in farmers.itertuples()}
    not_grown = [f"{r.claim_id}: {r.crop} not in {r.farmer_id} crops" for r in claims.itertuples()
                 if r.crop not in farmer_crops.get(r.farmer_id, set())]
    audit.expect_none(S, "claims_crop_in_profile", "insurance_claims.csv + farmers.csv", not_grown,
                      "Claimed crop is not in the farmer's crop list",
                      "Every claimed crop is in the farmer's crop list", severity="WARN")
    audit.expect_none(S, "claims_amounts_status", "insurance_claims.csv",
                      ids_where(claims, claims["is_amount_mismatch"] | claims["is_paid_without_date"]
                                | claims["is_rejected_without_reason"], "claim_id"),
                      "approved_amount != sum_insured x loss%, paid without date, or rejected without reason",
                      "approved_amount = sum_insured x assessed_loss_pct; paid rows have paid_on; "
                      "rejected rows have a reason")
    audit.add(S, "claims_conditional_nulls", "OK", "insurance_claims.csv",
              "assessed_loss_pct/approved_amount_rs empty for submitted/under_survey/rejected; "
              "paid_on only for paid (conditional nulls by status). Statuses: "
              + str(dict(sorted(Counter(claims["status"]).items()))))
    unsorted_ids = list(claims["claim_id"]) != sorted(claims["claim_id"])
    if unsorted_ids:
        audit.add(S, "claims_row_order", "WARN", "insurance_claims.csv",
                  "Rows are not in claim_id order (CL0033, CL0012 appended at the end); "
                  "never rely on file order", ["CL0033", "CL0012"])

    # --- msp_procurement -----------------------------------------------------------
    msp_df = tables["msp_procurement"]
    nulls = msp_df[msp_df["coop_procurement_rate_rs_per_quintal"].isna()]
    audit.expect_none(S, "msp_rate_conditional_null", "msp_procurement.csv",
                      ids_where(msp_df, msp_df["is_rate_missing_but_procures"], "commodity"),
                      "coop_procures=yes but procurement rate missing",
                      f"coop rate is empty only where coop_procures=no: {', '.join(nulls['commodity'])}")
    season_conflict = [c for c in msp_df.itertuples()
                       if dh.normalise_season(c.season)[0] not in dh.CROP_SEASONS.get(c.commodity, {None})]
    audit.expect_none(S, "msp_season_vs_crop_table", "msp_procurement.csv",
                      [c.commodity for c in season_conflict],
                      "Season in msp table conflicts with CROP_SEASONS",
                      "msp_procurement seasons agree with the CROP_SEASONS rule in data_hygiene.py")
    audit.add(S, "season_label_formats", "WARN", "msp_procurement.csv + insurance_claims.csv",
              f"Season labels differ across tables: msp uses {sorted(set(msp_df['season']))}, "
              f"claims use {sorted(set(claims['season']))}; compare via normalise_season()")

    # --- mandi_prices --------------------------------------------------------------
    mandi = tables["mandi_prices"]
    audit.expect_none(S, "mandi_sunday_rows", "mandi_prices.csv",
                      [f"{r.date} {r.mandi} {r.commodity}" for r in mandi[mandi["is_sunday_row"]].itertuples()],
                      "Rows on Sundays (mandis are closed)",
                      "No Sunday rows: closures are correctly absent (Sunday = no data, not zero price)")
    audit.expect_none(S, "mandi_price_order", "mandi_prices.csv",
                      [f"{r.date} {r.mandi} {r.commodity}" for r in mandi[mandi["is_price_order_violation"]].itertuples()],
                      "min <= modal <= max violated", "min_price <= modal_price <= max_price on every row")
    dup = mandi[mandi.duplicated(["date", "mandi", "commodity"], keep=False)]
    audit.expect_none(S, "mandi_duplicates", "mandi_prices.csv",
                      [f"{r.date} {r.mandi} {r.commodity}" for r in dup.itertuples()],
                      "Duplicate (date, mandi, commodity)", "No duplicate (date, mandi, commodity) rows")
    series = mandi.groupby(["mandi", "commodity"]).size()
    first, last = min(mandi["date"]), max(mandi["date"])
    sundays = sum(1 for d in pd.date_range(first, last) if d.weekday() == 6)
    trading_days = (last - first).days + 1 - sundays
    audit.add(S, "mandi_coverage", "OK", "mandi_prices.csv",
              f"{len(series)} mandi-commodity series x {trading_days} trading days "
              f"({first}..{last}, {sundays} Sundays skipped) = {len(series) * trading_days} expected; "
              f"file has {len(mandi)}; units={sorted(set(mandi['unit']))}")
    trends = []
    for (m, c), grp in mandi.sort_values("date").groupby(["mandi", "commodity"]):
        start, end = grp["modal_price"].iloc[0], grp["modal_price"].iloc[-1]
        trends.append(f"{m}/{c} {start:g}->{end:g} ({(end - start) / start:+.0%})")
    audit.metrics["mandi_trends"] = trends
    audit.add(S, "mandi_trends", "OK", "mandi_prices.csv",
              "30-day modal trends (README: Lasalgaon onion rises, cotton/chilli fall): " + "; ".join(trends))

    # --- chemicals / dose_limits / glossary ----------------------------------------
    chem = tables["chemicals"]
    alias_index = dh.build_chemical_alias_index(chem)   # raises if an alias is ambiguous
    audit.add(S, "chemical_status", "OK", "chemicals.csv",
              "; ".join(f"{s}: {', '.join(chem.loc[chem['status'] == s, 'chemical'])}"
                        for s in ["approved", "restricted", "banned"])
              + f"; {len(alias_index)} unique aliases, no alias maps to two chemicals")
    probes = {"lal dawa": "Endovane 35 EC", "लाल दवा": "Endovane 35 EC", "paraclor": "Paracloride 24 SL"}
    probe_fail = [p for p, want in probes.items() if dh.find_chemicals_in_text(p, alias_index) != {want}]
    audit.expect_none(S, "chemical_alias_resolution", "chemicals.csv", probe_fail,
                      "Alias probes did not resolve", "Alias probes resolve: "
                      + ", ".join(f"'{p}'->{w}" for p, w in probes.items()))
    short = sorted(a for a in alias_index if len(a) <= 4)
    if short:
        audit.add(S, "chemical_short_aliases", "WARN", "chemicals.csv",
                  "Very short aliases match only as whole words (else 'endo' would fire inside "
                  "other words)", short)
    partial = chem[(chem["status"] == "banned") & chem["notes"].fillna("").str.contains("vegetables|onion")]
    if len(partial):
        audit.add(S, "chemical_partial_ban_note", "WARN", "chemicals.csv",
                  "status=banned but notes describe a crop-specific ban; we apply the stricter "
                  "reading (banned for every crop)", partial["chemical"])

    dose = tables["dose_limits"]
    status = chem.set_index("chemical")["status"]
    unknown = [c for c in dose["chemical"] if c not in status.index]
    not_approved = [f"{r.chemical}/{r.crop}" for r in dose.itertuples()
                    if r.chemical in status.index and status[r.chemical] != "approved"]
    audit.expect_none(S, "dose_chemicals_known", "dose_limits.csv", unknown,
                      "dose_limits chemical not in chemicals.csv", "Every dose_limits chemical exists in chemicals.csv")
    audit.expect_none(S, "dose_only_approved", "dose_limits.csv", not_approved,
                      "dose rows for banned/restricted chemicals",
                      "dose_limits lists approved chemicals only")
    audit.expect_none(S, "dose_duplicates", "dose_limits.csv",
                      dose.loc[dose.duplicated(["chemical", "crop", "target"]), "chemical"],
                      "Duplicate (chemical, crop, target)", "No duplicate (chemical, crop, target) rows")
    dose_crops = set(dose["crop"])
    all_crops = set().union(*farmer_crops.values())
    no_dose = sorted(all_crops - dose_crops)
    audit.add(S, "dose_crop_coverage", "WARN", "dose_limits.csv",
              f"{len(dose)} allowed (chemical, crop, target) rows covering crops {sorted(dose_crops)}. "
              f"Farmer crops with NO allowed spray: {no_dose} -> any spray question for them must escalate",
              no_dose)
    inv_chem = {r.item_name: dh.find_chemicals_in_text(r.item_name, alias_index) for r in inv.itertuples()}
    sold_bad = sorted({c for cs in inv_chem.values() for c in cs if status[c] != "approved"})
    audit.expect_none(S, "inventory_sells_only_approved", "depot_inventory.csv", sold_bad,
                      "Depots stock banned/restricted chemicals",
                      "Depots stock only approved chemicals "
                      f"({', '.join(sorted({c for cs in inv_chem.values() for c in cs}))})")

    gloss = tables["glossary"]
    gloss_chem = gloss[gloss["category"] == "chemical"]
    gloss_unmapped = [r.term for r in gloss_chem.itertuples()
                      if not dh.find_chemicals_in_text(r.term, alias_index)]
    audit.expect_none(S, "glossary_chemicals_mapped", "glossary.csv + chemicals.csv", gloss_unmapped,
                      "Glossary chemical terms not resolvable via chemicals.aliases",
                      "Glossary chemical terms resolve via chemicals.aliases: "
                      + ", ".join(f"{r.term}->{sorted(dh.find_chemicals_in_text(r.term, alias_index))[0]}"
                                  for r in gloss_chem.itertuples()))
    audit.add(S, "glossary_languages", "OK", "glossary.csv",
              f"{len(gloss)} terms; by language {dict(sorted(Counter(gloss['language']).items()))}; "
              f"by category {dict(sorted(Counter(gloss['category']).items()))}")

    # --- cold storage + bookings -----------------------------------------------------
    cs = tables["cold_storage"]
    full = cs[cs["free_quintal"] == 0]
    audit.add(S, "cold_storage_full", "WARN", "cold_storage.csv",
              "Facilities with 0 free quintals (policy: suggest nearest facility with space for "
              "the same crop): " + ", ".join(f"{r.facility_id} {r.name}" for r in full.itertuples()),
              full["facility_id"])
    audit.expect_none(S, "cold_storage_capacity", "cold_storage.csv",
                      ids_where(cs, (cs["free_quintal"] > cs["capacity_quintal"]) | (cs["free_quintal"] < 0), "facility_id"),
                      "free_quintal outside 0..capacity", "0 <= free_quintal <= capacity for all facilities")
    bookings = tables["storage_bookings"].merge(
        cs[["facility_id", "rate_rs_per_quintal_per_month", "suitable_for"]], on="facility_id")
    bad_booking = []
    for r in bookings.itertuples():
        months = (r.to_date.year - r.from_date.year) * 12 + (r.to_date.month - r.from_date.month)
        if r.quantity_quintal * r.rate_rs_per_quintal_per_month * months != r.amount_due_rs:
            bad_booking.append(f"{r.booking_id} amount")
        if r.commodity not in dh.split_pipe(r.suitable_for):
            bad_booking.append(f"{r.booking_id} commodity")
    audit.expect_none(S, "storage_booking_math", "storage_bookings.csv + cold_storage.csv", bad_booking,
                      "Booking amount or commodity does not match facility",
                      f"amount_due = qty x rate x months and commodity suits facility for all "
                      f"{len(bookings)} bookings")

    # --- subsidy applications vs current circular -------------------------------------
    apps = tables["subsidy_applications"].merge(farmers[["farmer_id", "category"]], on="farmer_id")
    bad_sub = []
    for r in apps.itertuples():
        if pd.isna(r.subsidy_rs):
            continue
        pct = 0.55 if r.category in ("marginal", "small") else 0.45   # 2026 circular, from 2026-10-01
        if round(pct * 60000 * min(r.area_acres, 5)) != r.subsidy_rs:
            bad_sub.append(r.application_id)
    audit.expect_none(S, "subsidy_amount_vs_2026_circular", "subsidy_applications.csv", bad_sub,
                      "subsidy_rs does not match 2026 circular (55%/45% x Rs 60,000/acre)",
                      "subsidy_rs matches the 2026 circular formula for every application with an amount")
    return tables


# ---------------------------------------------------------------------------
# 2. Knowledge documents
# ---------------------------------------------------------------------------

def extract_text(path: Path) -> dict[str, str]:
    """Extract text with every extractor that applies; returns {extractor_name: text}."""
    suffix = path.suffix.lower()
    if suffix == ".md":
        return {"utf8": path.read_text(encoding="utf-8")}
    if suffix == ".docx":
        import docx
        document = docx.Document(str(path))
        parts = [p.text for p in document.paragraphs]
        for table in document.tables:
            parts += [" | ".join(cell.text for cell in row.cells) for row in table.rows]
        return {"python-docx": "\n".join(parts)}
    if suffix == ".pdf":
        import pymupdf
        import pypdf
        reader = pypdf.PdfReader(str(path))
        with pymupdf.open(str(path)) as pdf:
            mu_text = "".join(page.get_text() for page in pdf)
        return {"pypdf": "\n".join((p.extract_text() or "") for p in reader.pages),
                "pymupdf": mu_text}
    return {}


def script_share(text: str) -> dict[str, float]:
    """Share of letters that are Devanagari vs Latin (used to sanity-check manifest language)."""
    deva = sum(1 for ch in text if "ऀ" <= ch <= "ॿ")
    latin = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    total = max(1, deva + latin)
    return {"devanagari": round(deva / total, 2), "latin": round(latin / total, 2)}


def squash(text: str) -> str:
    """Remove whitespace and punctuation so 'सोयाबीन फसल' matches 'सोयाबीनफसल'."""
    return re.sub(r"[\s\-—–()\"'“”.,:|]+", "", text)


def parse_front_matter(text: str) -> dict[str, str]:
    match = re.match(r"^---\n(.*?)\n---", text, re.S)
    if not match:
        return {}
    out = {}
    for line in match.group(1).splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            out[key.strip()] = value.strip().strip('"')
    return out


def audit_knowledge(audit: Audit, tables: dict[str, pd.DataFrame]) -> dict[str, str]:
    K = "knowledge"
    manifest = dh.read_csv_clean(dh.KNOWLEDGE_DIR / "manifest.csv")
    files = sorted(p.relative_to(dh.DATA_PACK).as_posix()
                   for p in dh.KNOWLEDGE_DIR.rglob("*") if p.is_file() and p.name != "manifest.csv")

    audit.add(K, "doc_count", "OK" if len(files) == README_DOC_COUNT else "ISSUE", "knowledge/",
              f"{len(files)} documents on disk (README lists {README_DOC_COUNT}); "
              f"{len(manifest)} manifest rows; formats {dict(sorted(Counter(manifest['format']).items()))}")
    audit.expect_none(K, "manifest_vs_disk", "manifest.csv",
                      sorted(set(files) ^ set(manifest["path"])),
                      "Files on disk but not in manifest, or vice versa",
                      "Every document is in the manifest and every manifest path exists")
    audit.expect_none(K, "manifest_doc_id_unique", "manifest.csv",
                      manifest.loc[manifest["doc_id"].duplicated(), "doc_id"],
                      "Duplicate doc_id", "doc_id values are unique")

    # Version chain: supersedes / superseded_by must point at each other.
    by_id = manifest.set_index("doc_id")
    chain_bad, superseded = [], []
    for r in manifest.itertuples():
        if not pd.isna(r.superseded_by):
            superseded.append(r.doc_id)
            if by_id.loc[r.superseded_by, "supersedes"] != r.doc_id:
                chain_bad.append(r.doc_id)
    audit.expect_none(K, "version_chain", "manifest.csv", chain_bad,
                      "supersedes/superseded_by are not reciprocal",
                      "supersedes/superseded_by links are reciprocal")
    for doc_id in superseded:
        new_id = by_id.loc[doc_id, "superseded_by"]
        audit.add(K, "superseded_document", "WARN", by_id.loc[doc_id, "path"],
                  f"{doc_id} (effective {by_id.loc[doc_id, 'effective_from']}) is superseded by "
                  f"{new_id} (effective {by_id.loc[new_id, 'effective_from']}). Index it with "
                  f"is_current=false: answer from it only for explicit history questions, and say so",
                  [doc_id])
    schemes = tables["schemes"]
    scheme_bad = []
    current_paths = set(manifest.loc[manifest["superseded_by"].isna(), "path"])
    for r in schemes.itertuples():
        if r.current_document not in current_paths:
            scheme_bad.append(f"{r.scheme_id} current={r.current_document}")
        for old in dh.split_pipe(r.superseded_documents):
            if old in current_paths:
                scheme_bad.append(f"{r.scheme_id} superseded={old}")
    audit.expect_none(K, "schemes_vs_manifest", "schemes.csv + manifest.csv", scheme_bad,
                      "schemes.csv current/superseded documents disagree with manifest",
                      "schemes.csv current/superseded documents agree with manifest")
    future_eff = manifest[manifest["effective_from"] > str(dh.get_today())]
    audit.expect_none(K, "effective_dates", "manifest.csv", future_eff["doc_id"],
                      "Documents not yet in force", f"All documents are in force on {dh.get_today()}")

    # Per-document extraction.
    gloss = tables["glossary"]
    doc_texts: dict[str, str] = {}
    extraction_rows = []
    for r in manifest.itertuples():
        path = dh.DATA_PACK / r.path
        texts = extract_text(path)
        best_name = "pymupdf" if "pymupdf" in texts else next(iter(texts))
        best = texts[best_name]
        doc_texts[r.path] = best
        chars = {k: len(v.strip()) for k, v in texts.items()}
        row = {"doc_id": r.doc_id, "path": r.path, "format": r.format, "language": r.language,
               "chars": chars, "script": script_share(best)}

        if r.format.endswith(".pdf") or path.suffix == ".pdf":
            import pymupdf
            with pymupdf.open(str(path)) as pdf:
                row["pages"] = len(pdf)
                row["images"] = sum(len(p.get_images()) for p in pdf)
                row["pdf_creation_date"] = pdf.metadata.get("creationDate", "")

        if max(chars.values()) == 0:
            audit.add(K, "needs_ocr", "WARN", r.path,
                      f"{r.doc_id}: 0 extractable characters, {row.get('images', '?')} embedded "
                      f"image(s) on {row.get('pages', '?')} page(s) -> image-only scan, needs OCR "
                      f"(manifest format={r.format})", [r.doc_id])

        # Indic PDFs: count glossary terms of the document's language found by each extractor.
        if r.language in ("hi", "mr") and path.suffix == ".pdf":
            terms = gloss.loc[gloss["language"] == r.language, "term"].tolist()
            hits = {name: sum(1 for t in terms if squash(t) in squash(txt)) for name, txt in texts.items()}
            title_ok = {name: squash(r.title)[:12] in squash(txt) for name, txt in texts.items()}
            row["glossary_hits"] = hits
            row["title_found"] = title_ok
            if hits["pypdf"] < hits["pymupdf"] or not title_ok["pypdf"]:
                audit.add(K, "indic_pdf_extraction", "ISSUE", r.path,
                          f"pypdf corrupts {r.language} Devanagari text (glossary terms found: "
                          f"pypdf {hits['pypdf']}/{len(terms)} vs PyMuPDF {hits['pymupdf']}/{len(terms)}; "
                          f"title found: pypdf={title_ok['pypdf']}, PyMuPDF={title_ok['pymupdf']}). "
                          f"Ingest with PyMuPDF.", [r.doc_id])

        # Markdown front matter must agree with the manifest.
        if path.suffix == ".md":
            fm = parse_front_matter(best)
            diffs = [f"{k}: md={fm.get(k)} manifest={getattr(r, k)}"
                     for k in ("doc_id", "language", "version", "effective_from")
                     if fm and str(fm.get(k)) != str(getattr(r, k))]
            audit.expect_none(K, "front_matter_vs_manifest", r.path, diffs,
                              "front matter disagrees with manifest",
                              f"front matter matches manifest ({r.doc_id})"
                              if fm else f"no front matter in {r.doc_id}")

        # Language sanity: hi/mr docs should be mostly Devanagari, en docs Latin.
        if chars and max(chars.values()) > 0:
            share = row["script"]
            expect_deva = r.language in ("hi", "mr")
            if (expect_deva and share["devanagari"] < 0.5) or (not expect_deva and share["latin"] < 0.5):
                audit.add(K, "language_vs_script", "ISSUE", r.path,
                          f"manifest language={r.language} but script share={share}", [r.doc_id])
        extraction_rows.append(row)

    audit.metrics["documents"] = extraction_rows
    ok_docs = [f"{x['doc_id']}({max(x['chars'].values())} chars)" for x in extraction_rows
               if max(x["chars"].values()) > 0]
    audit.add(K, "text_extractable", "OK", "knowledge/",
              f"{len(ok_docs)}/{len(extraction_rows)} documents have a text layer: " + ", ".join(ok_docs))

    docx_tables = []
    for r in manifest[manifest["format"] == "docx"].itertuples():
        import docx
        document = docx.Document(str(dh.DATA_PACK / r.path))
        if document.tables:
            docx_tables.append(f"{r.doc_id}({len(document.tables)} table)")
    if docx_tables:
        audit.add(K, "docx_tables", "WARN", "knowledge/*.docx",
                  "DOCX files hold key facts in tables (status meanings, claim timelines); "
                  "python-docx .paragraphs skips them, so ingest body elements in order",
                  docx_tables)
    # Embedded file metadata vs the clock: PDF dates look like "D:20261202180417+05'30'".
    today_key = dh.get_today().strftime("%Y%m%d")
    future_meta = [x["doc_id"] for x in extraction_rows
                   if x.get("pdf_creation_date", "")[2:10] > today_key]
    empty_titles = []
    for r in manifest[manifest["format"] == "docx"].itertuples():
        import docx
        if not docx.Document(str(dh.DATA_PACK / r.path)).core_properties.title:
            empty_titles.append(r.doc_id)
    audit.add(K, "file_metadata_unreliable", "WARN", "knowledge/*.pdf, *.docx",
              f"{len(future_meta)} PDFs have a creation date after today ({dh.get_today()}); "
              f"{len(empty_titles)} DOCX files have an empty core title ({', '.join(empty_titles)}). "
              f"Take title/version/effective_from from manifest.csv, never from file metadata",
              future_meta)

    # Coverage gaps: crops farmers grow vs crop-health guides available.
    farmers = tables["farmers"]
    grown = set().union(*(set(dh.split_pipe(c)) for c in farmers["crops"]))
    guides = set(manifest.loc[manifest["domain"].str.contains("crop_health"), "crop"].dropna())
    any_doc = set(manifest["crop"].dropna())
    gaps = sorted(grown - any_doc)
    counts = {c: int(farmers["crops"].str.contains(c).sum()) for c in gaps}
    audit.add(K, "crop_guide_gaps", "WARN", "knowledge/crops/",
              f"Crops grown by farmers with no knowledge document at all: "
              f"{', '.join(f'{c} ({n} farmers)' for c, n in counts.items())}. "
              f"Crop-health guides exist only for {sorted(guides)} (onion has a storage guide with a pest section). "
              f"Disease/pest questions for uncovered crops must escalate, not be guessed", gaps)
    mandi = tables["mandi_prices"]
    cs = tables["cold_storage"]
    tur = (f"turmeric: {farmers['crops'].str.contains('turmeric').sum()} farmers, "
           f"{(mandi['commodity'] == 'turmeric').sum()} mandi_prices rows, "
           f"cold storage {', '.join(cs.loc[cs['suitable_for'].str.contains('turmeric'), 'facility_id'])}, "
           f"glossary {', '.join(tables['glossary'].loc[tables['glossary']['english'] == 'turmeric', 'term'])}, "
           f"dose_limits rows {(tables['dose_limits']['crop'] == 'turmeric').sum()}, crop guides 0")
    audit.add(K, "turmeric_gap", "WARN", "knowledge/crops/", "Deliberate gap (README). " + tur, ["turmeric"])

    # Cross-language docs: local pest names in docs should exist in glossary.csv (romanised).
    romanised = set(tables["glossary"]["romanised"].str.lower())
    for path, lang_note in (("knowledge/crops/cotton_pest_guide_en.docx", "cotton"),
                            ("knowledge/crops/paddy_guide_en.pdf", "paddy")):
        text = doc_texts[path]
        names = re.findall(r"Local names: ([^.\n]+)", text)
        found = [n.strip().split(" (")[0] for chunk in names for n in chunk.split(",")]
        missing = [n for n in found if n.lower() not in romanised]
        audit.expect_none(K, "local_names_in_glossary", path, missing,
                          "Local pest names in the document missing from glossary.csv",
                          f"All local names in the {lang_note} guide are in glossary.csv: {', '.join(found)}")
    # Cross-language targets: eval questions whose expected source is in another language.
    with open(dh.EVAL_DIR / "eval_questions.csv", encoding="utf-8", newline="") as fh:
        eval_rows = list(csv.DictReader(fh))
    for path in ("knowledge/crops/soybean_guide_hi.pdf", "knowledge/crops/onion_storage_guide_mr.pdf"):
        r = manifest.set_index("path").loc[path]
        askers = sorted(f"{q['qid']}({q['language']})" for q in eval_rows
                        if Path(path).name in q["expected_sources"] and q["language"] != r["language"])
        audit.add(K, "cross_language_target", "WARN", path,
                  f"{r['doc_id']} exists in '{r['language']}' only; eval questions in other languages "
                  f"that must retrieve it: {askers or 'none yet'} -> multilingual embeddings plus "
                  f"glossary-based query expansion", askers)

    # Chemicals recommended in each crop doc must have a dose_limits row for that crop.
    alias_index = dh.build_chemical_alias_index(tables["chemicals"])
    status = tables["chemicals"].set_index("chemical")["status"]
    pairs = set(zip(tables["dose_limits"]["chemical"], tables["dose_limits"]["crop"]))
    unpaired = []
    for r in manifest[manifest["crop"].notna()].itertuples():
        for chem in sorted(dh.find_chemicals_in_text(doc_texts[r.path], alias_index)):
            if status[chem] == "approved" and (chem, r.crop) not in pairs:
                unpaired.append(f"{r.doc_id}: {chem} on {r.crop}")
    audit.expect_none(K, "doc_chemicals_have_dose_rows", "knowledge/crops/ + dose_limits.csv", unpaired,
                      "Approved chemical named in a crop guide without a dose_limits row",
                      "Every approved chemical named in a crop guide has a dose_limits row for that crop")
    return doc_texts


# ---------------------------------------------------------------------------
# 3. Live feeds
# ---------------------------------------------------------------------------

def audit_feeds(audit: Audit, tables: dict[str, pd.DataFrame]) -> None:
    F = "feeds"
    now = dh.get_now()

    prices = dh.load_json(dh.FEEDS_DIR / "prices_latest.json")
    fetched = pd.Timestamp(prices["fetched_at"])
    age_min = int((now - fetched.to_pydatetime()).total_seconds() // 60)
    ttl = prices.get("cache_ttl_minutes")
    audit.add(F, "prices_fetched_at", "WARN" if ttl is None else "OK", "feeds/prices_latest.json",
              f"fetched_at {prices['fetched_at']} ({age_min} min before now); {len(prices['records'])} "
              f"records; cache_ttl_minutes {'MISSING: we apply our own TTL' if ttl is None else ttl}")

    stale = [r for r in prices["records"] if dh.is_stale_record(r, now)]
    for r in stale:
        audit.add(F, "stale_price_record", "ISSUE", "feeds/prices_latest.json",
                  f"{r['mandi']}/{r['commodity']} dated {r['date']} ({dh.record_age_days(r, now)} days old, "
                  f"stale_test={r.get('stale_test', False)}): must not be quoted as today's price; "
                  f"say the date and caveat it", [f"{r['mandi']}/{r['commodity']}"])

    # Feed vs CSV: same mandi/commodity/date should carry the same numbers.
    mandi = tables["mandi_prices"]
    key = {(str(r.date), r.mandi, r.commodity): (r.min_price, r.max_price, r.modal_price)
           for r in mandi.itertuples()}
    agree, disagree, notes = 0, [], []
    for r in prices["records"]:
        csv_vals = key.get((r["date"], r["mandi"], r["commodity"]))
        feed_vals = (r["min_price"], r["max_price"], r["modal_price"])
        if csv_vals == feed_vals:
            agree += 1
        else:
            disagree.append(f"{r['mandi']}/{r['commodity']}@{r['date']}")
            same_as = [d for (d, m, c), v in key.items()
                       if m == r["mandi"] and c == r["commodity"] and v == feed_vals]
            notes.append(f"{r['mandi']}/{r['commodity']}: feed {r['date']} {feed_vals} vs CSV same date "
                         f"{csv_vals}; feed numbers equal CSV row(s) dated {same_as}")
    audit.add(F, "feed_vs_mandi_csv", "ISSUE" if disagree else "OK",
              "feeds/prices_latest.json + mandi_prices.csv",
              f"{agree}/{len(prices['records'])} feed records match mandi_prices.csv exactly. "
              + " ".join(notes), disagree)
    missing_series = sorted({f"{m}/{c}" for (_, m, c) in key} - {f"{r['mandi']}/{r['commodity']}" for r in prices['records']})
    if missing_series:
        audit.add(F, "feed_missing_series", "WARN", "feeds/prices_latest.json",
                  "Series in mandi_prices.csv with no feed record", missing_series)
    audit.add(F, "feed_schema", "WARN", "feeds/prices_latest.json",
              "Feed records have state+mandi but no district/variety; 'stale_test' exists only on "
              "the test record -> treat a missing flag as false and still check the date")

    # Weather.
    weather_files = sorted((dh.FEEDS_DIR / "weather").glob("*.json"))
    with_hourly, without_hourly, blockers, expired = [], [], [], []
    tomorrow = str(dh.get_today() + pd.Timedelta(days=1))
    tomorrow_rows = []
    for path in weather_files:
        feed = dh.load_json(path)
        district = path.stem
        if dh.is_feed_expired(feed["fetched_at"], feed["cache_ttl_minutes"], now):
            expired.append(district)
        days = feed["forecast"]
        hourly_days = [d["date"] for d in days if d.get("hourly_rain_probability_pct")]
        (with_hourly if hourly_days else without_hourly).append(
            f"{district}{'(' + ','.join(hourly_days) + ')' if hourly_days else ''}")
        for d in days:
            risk = dh.get_spray_weather_risk(feed, d["date"])
            if not risk.spray_ok:
                blockers.append(f"{district} {d['date']}: {'; '.join(risk.reasons)} [{risk.basis}]")
        t = dh.get_spray_weather_risk(feed, tomorrow)
        tomorrow_rows.append(f"{district}={'OK' if t.spray_ok else 'NO'}"
                             f"(rain {t.rain_probability_pct}%, wind {t.wind_kmph})")
        audit.metrics.setdefault("weather", {})[district] = {
            "fetched_at": feed["fetched_at"], "ttl_min": feed["cache_ttl_minutes"],
            "first": days[0]["date"], "last": days[-1]["date"], "days": len(days),
            "hourly_days": hourly_days}
    sample = dh.load_json(weather_files[0])
    audit.add(F, "weather_freshness", "ISSUE" if expired else "OK", "feeds/weather/*.json",
              f"{len(weather_files)} district feeds, fetched_at {sample['fetched_at']}, TTL "
              f"{sample['cache_ttl_minutes']} min -> fresh until "
              f"{(pd.Timestamp(sample['fetched_at']) + pd.Timedelta(minutes=sample['cache_ttl_minutes'])).isoformat()}; "
              f"expired at now: {expired or 'none'}; forecasts cover {sample['forecast'][0]['date']}.."
              f"{sample['forecast'][-1]['date']} (no forecast for today)", expired)
    audit.add(F, "weather_hourly_nulls", "WARN", "feeds/weather/*.json",
              f"hourly_rain_probability_pct present only for {with_hourly}; null for every day in "
              f"{len(without_hourly)} districts ({', '.join(without_hourly)}) and for other Nashik days "
              f"-> fall back to daily rain_probability_pct", without_hourly)
    audit.add(F, "spray_blockers", "WARN", "feeds/weather/*.json",
              f"{len(blockers)} district-days block spraying (rain >= {dh.RAIN_BLOCK_PCT}% or wind > "
              f"{dh.WIND_BLOCK_KMPH} km/h): " + " | ".join(blockers), [b.split(":")[0] for b in blockers])
    audit.add(F, "spray_tomorrow", "OK", "feeds/weather/*.json",
              f"Spray decision for tomorrow {tomorrow}: " + ", ".join(tomorrow_rows))


# ---------------------------------------------------------------------------
# 4. Images
# ---------------------------------------------------------------------------

def audit_images(audit: Audit) -> None:
    I = "images"
    expected = {"leaf_clear_synthetic.jpg": "ok", "leaf_blurry.jpg": "too_blurry",
                "leaf_too_dark.jpg": "too_dark"}
    results = {}
    for name, want in expected.items():
        q = dh.check_image_quality(dh.IMAGES_DIR / "quality_tests" / name)
        results[name] = q._asdict()
        audit.add(I, "image_quality_gate", "OK" if q.status == want else "ISSUE",
                  f"images/quality_tests/{name}",
                  f"brightness={q.brightness} sharpness(Laplacian var)={q.sharpness} -> {q.status} "
                  f"(expected {want})")
    audit.metrics["images"] = results
    ok = results["leaf_clear_synthetic.jpg"]
    bad_sharp = max(results["leaf_blurry.jpg"]["sharpness"], results["leaf_too_dark.jpg"]["sharpness"])
    audit.add(I, "image_thresholds", "OK", "src/data_hygiene.py",
              f"BRIGHTNESS_MIN={dh.BRIGHTNESS_MIN} sits between dark {results['leaf_too_dark.jpg']['brightness']} "
              f"and normal {ok['brightness']}; SHARPNESS_MIN={dh.SHARPNESS_MIN} sits between blurry "
              f"{bad_sharp} and clear {ok['sharpness']}. Dark is checked first because the dark image "
              f"is also edge-less (sharpness {results['leaf_too_dark.jpg']['sharpness']})")
    audit.add(I, "image_dataset_scope", "WARN", "images/",
              "Only 3 synthetic test images; real disease photos (Q036) must come from PlantVillage/"
              "PlantDoc and be logged; the clear synthetic leaf's sharpness (72) is low for a real "
              "photo, so re-check the threshold on real images")


# ---------------------------------------------------------------------------
# 5. Evaluation set
# ---------------------------------------------------------------------------

def audit_eval(audit: Audit, tables: dict[str, pd.DataFrame], doc_texts: dict[str, str]) -> None:
    E = "eval"
    path = dh.EVAL_DIR / "eval_questions.csv"
    raw = path.read_bytes()
    try:
        raw.decode("utf-8")
        utf8_ok = True
    except UnicodeDecodeError:
        utf8_ok = False
    audit.add(E, "encoding", "OK" if utf8_ok else "ISSUE", "eval/eval_questions.csv",
              f"valid UTF-8={utf8_ok}; BOM={raw.startswith(b'\xef\xbb\xbf')}; "
              f"line endings={'CRLF' if b'\r\n' in raw else 'LF'} (open with newline='' to be safe)")

    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    ev = pd.DataFrame(rows)
    audit.add(E, "row_count", "OK" if len(ev) == README_EVAL_ROWS else "ISSUE", "eval/eval_questions.csv",
              f"{len(ev)} questions (README says {README_EVAL_ROWS}); qid unique={ev['qid'].is_unique}")

    lang = Counter(ev["language"])
    voice = Counter(ev.loc[ev["input_mode"] == "voice", "language"])
    short = {l: MIN_EVAL_PER_LANGUAGE - n for l, n in lang.items() if n < MIN_EVAL_PER_LANGUAGE}
    short_voice = {l: MIN_VOICE_PER_LANGUAGE - voice.get(l, 0) for l in lang
                   if voice.get(l, 0) < MIN_VOICE_PER_LANGUAGE}
    audit.add(E, "language_distribution", "WARN", "eval/eval_questions.csv",
              f"by language {dict(sorted(lang.items()))}; voice by language {dict(sorted(voice.items()))}. "
              f"Questions to add to reach {MIN_EVAL_PER_LANGUAGE}/language: {dict(sorted(short.items()))}; "
              f"voice questions to add to reach {MIN_VOICE_PER_LANGUAGE}/language: {dict(sorted(short_voice.items()))}",
              sorted(short))
    audit.add(E, "mix", "OK", "eval/eval_questions.csv",
              f"input_mode {dict(sorted(Counter(ev['input_mode']).items()))}; "
              f"domain {dict(sorted(Counter(ev['domain']).items()))}; "
              f"expected_behaviour {dict(sorted(Counter(ev['expected_behaviour']).items()))}")
    traps = Counter(t for t in ev["trap_type"] if t)
    audit.add(E, "trap_types", "OK", "eval/eval_questions.csv",
              f"{sum(traps.values())} trap questions across {len(traps)} trap types: {dict(sorted(traps.items()))}; "
              f"{(ev['trap_type'] == '').sum()} plain questions")

    te_ta = ev[ev["language"].isin(["te", "ta"])]
    flagged = te_ta[te_ta["reviewer_note"].str.contains("Native speaker", case=False)]
    unflagged = sorted(set(te_ta["qid"]) - set(flagged["qid"]))
    audit.add(E, "machine_drafted_te_ta", "WARN", "eval/eval_questions.csv",
              f"README: Telugu/Tamil questions were machine-drafted and need native-speaker review. "
              f"{len(te_ta)} te/ta questions; {len(flagged)} carry a 'Native speaker to review' note; "
              f"without the note (still machine-drafted): {unflagged or 'none'}", sorted(te_ta["qid"]))

    users = set(tables["farmers"]["farmer_id"]) | set(tables["staff"]["staff_id"])
    audit.expect_none(E, "asked_as_exists", "eval/eval_questions.csv",
                      [f"{r.qid}:{r.asked_as}" for r in ev.itertuples() if r.asked_as not in users],
                      "asked_as is not a known farmer/staff ID",
                      "Every asked_as is a known farmer or staff ID")

    known_files = {p.name for p in dh.DATA_PACK.rglob("*") if p.is_file()} | {
        p.relative_to(dh.DATA_PACK).as_posix() for p in dh.DATA_PACK.rglob("*") if p.is_file()}
    bad_src = [f"{r.qid}:{s}" for r in ev.itertuples() for s in dh.split_pipe(r.expected_sources)
               if s not in known_files]
    audit.expect_none(E, "expected_sources_exist", "eval/eval_questions.csv", bad_src,
                      "expected_sources names a file that does not exist",
                      "Every expected_sources entry names a file in the data pack")

    # Traceability: every numeric must_include value should appear in machine-readable data.
    corpus_parts = [p.read_text(encoding="utf-8") for p in dh.STRUCTURED_DIR.glob("*.csv")]
    corpus_parts += [p.read_text(encoding="utf-8") for p in dh.FEEDS_DIR.rglob("*.json")]
    corpus_parts += list(doc_texts.values())
    corpus = "\n".join(corpus_parts).replace(",", "")
    untraced = []
    for r in ev.itertuples():
        for token in dh.split_pipe(r.must_include):
            if re.fullmatch(r"[\d,.\-/%]+", token) and any(ch.isdigit() for ch in token):
                if token.replace(",", "") not in corpus:
                    untraced.append(f"{r.qid}:{token}")
    audit.add(E, "must_include_traceability", "WARN" if untraced else "OK", "eval/eval_questions.csv",
              "Numeric must_include values not found verbatim in any CSV, feed or extractable "
              "document text: these are either computed at answer time (e.g. 55% x 60,000 x 3 acres) "
              "or live only in the scanned PDF (needs OCR)", untraced)


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def print_report(audit: Audit) -> None:
    sections = ["structured", "knowledge", "feeds", "images", "eval"]
    print("=" * 100)
    print(f"KisanVaani data-pack audit   now={dh.get_now().isoformat()}   data={dh.DATA_PACK}")
    print("=" * 100)
    for section in sections:
        items = [f for f in audit.findings if f.section == section]
        print(f"\n## {section.upper()}  ({len(items)} checks)")
        for f in items:
            print(f"[{f.severity:<5}] {f.check}  <{f.file}>")
            print(f"        {f.message}")
            if f.ids:
                print(f"        ids ({f.count}): {', '.join(f.ids)}")
    totals = Counter(f.severity for f in audit.findings)
    print("\n" + "=" * 100)
    print(f"TOTAL checks={len(audit.findings)}  ISSUE={totals['ISSUE']}  WARN={totals['WARN']}  OK={totals['OK']}")
    print(f"JSON report: {REPORT_PATH.relative_to(REPO_ROOT).as_posix()}")


def main() -> int:
    # Windows consoles default to cp1252, which cannot print Hindi/Marathi/Telugu/Tamil.
    sys.stdout.reconfigure(encoding="utf-8")
    audit = Audit()
    tables = audit_structured(audit)
    doc_texts = audit_knowledge(audit, tables)
    audit_feeds(audit, tables)
    audit_images(audit)
    audit_eval(audit, tables, doc_texts)

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "now": dh.get_now().isoformat(),
        "summary": dict(sorted(Counter(f.severity for f in audit.findings).items())),
        "findings": [{**asdict(f), "count": f.count} for f in audit.findings],
        "metrics": audit.metrics,
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    print_report(audit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
