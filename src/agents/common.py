"""agents/common.py — small helpers shared by the domain agents (no data access of their own)."""

from __future__ import annotations

from datetime import date

from src import data_hygiene as dh
from src.agents.base import AgentContext, AgentResult

CROP_GUIDES = {"soybean": "KB-CROP-SOY-HI", "cotton": "KB-CROP-COT-EN", "paddy": "KB-CROP-PAD-EN",
               "onion": "KB-CROP-ONI-MR"}
SPRAY_RULE_SECTIONS = {"KB-CROP-SOY-HI": r"ड़काव\s*के\s*नियम|ड़कावकेनियम",
                       "KB-CROP-COT-EN": r"\d\.\s*Spraying rules"}

POLICY = {
    "safety": "KB-COOP-SAFE-EN", "ordering": "KB-COOP-ORD-EN", "cold_storage": "KB-COOP-CS-EN",
    "payments": "KB-COOP-PAY-EN", "kcc": "KB-FIN-KCC-EN", "insurance": "KB-FIN-INS-EN",
    "drip": "KB-SCH-DRIP-2026", "drip_old": "KB-SCH-DRIP-2025", "onion": "KB-CROP-ONI-MR",
}


def as_date(value) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value if type(value) is date else value.date()
    return date.fromisoformat(str(value)[:10])


def iso(value) -> str:
    d = as_date(value)
    return d.isoformat() if d else "-"


def truthy(value) -> bool:
    return bool(value) and str(value).lower() not in {"0", "false", "none"}


def cite_doc(ctx: AgentContext, res: AgentResult, doc_id: str, section: str = "") -> None:
    try:
        res.cite(ctx.docs.filename(doc_id), "document", section, doc_id)
    except KeyError:
        pass


def cite_doc_line(ctx: AgentContext, res: AgentResult, doc_id: str, pattern: str) -> str | None:
    """Cite the section of `doc_id` that contains `pattern`; return the exact line (or None)."""
    found = ctx.docs.find_line(doc_id, pattern) if ctx.docs else None
    if found:
        line, section = found
        cite_doc(ctx, res, doc_id, section)
        return line
    cite_doc(ctx, res, doc_id)
    return None


def staff_name(ctx: AgentContext, staff_id: str | None) -> str:
    if not staff_id:
        return "-"
    rows = ctx.safety.staff[ctx.safety.staff["staff_id"] == staff_id]
    return str(rows.iloc[0]["name"]) if len(rows) else staff_id


def place_district(ctx: AgentContext, place: str) -> str | None:
    """District of a mandi, depot village, cold-store location or district name (from tables)."""
    p = place.lower()
    for d in ctx.reference("depots"):
        if d["district"].lower() == p or p in [v.lower() for v in dh.split_pipe(d["villages_served"])]:
            return d["district"]
    for c in ctx.reference("cold_storage"):
        if c["location"].lower() == p:
            return c["district"]
    for m in ctx.reference("mandi_prices"):
        if m["mandi"].lower() == p:
            return m["district"]
    return None


def target_district(ctx: AgentContext) -> str | None:
    """District the question is about: a place in the question, else the farmer's, else staff's."""
    for place in ctx.entities.places:
        district = place_district(ctx, place)
        if district:
            return district
    if ctx.profile and ctx.profile.get("district"):
        return ctx.profile["district"]
    return ctx.auth.district
