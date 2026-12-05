"""
agents/schemes.py — drip subsidy rules, subsidy applications, and superseded circulars.

The subsidy numbers (rate %, unit-cost cap per acre, area limit) are parsed from the retrieved
text of the CURRENT circular (KB-SCH-DRIP-2026) — a verified RAG source — and the arithmetic is
done in Python, never by an LLM. The superseded 2025 circular (scanned, read by OCR) is used only
for explicit history questions (knowledge_store.is_historical_query), and is labelled superseded.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.agents.base import AgentContext, AgentResult
from src.agents.common import POLICY, cite_doc, cite_doc_line, iso
from src.i18n import inr, num, status, term
from src.knowledge_store import is_historical_query

CATEGORY_LABELS = {
    "small_marginal": {"en": "small and marginal", "hi": "छोटे और सीमांत", "hi-en": "small aur marginal",
                       "mr": "लहान व अल्पभूधारक", "te": "చిన్న, సన్నకారు", "ta": "சிறு, குறு"},
    "other": {"en": "other", "hi": "अन्य (बड़े)", "hi-en": "baaki (other)", "mr": "इतर",
              "te": "ఇతర", "ta": "மற்ற"},
}


@dataclass(frozen=True)
class DripRules:
    circular: str
    effective: str
    pct_small: int
    pct_other: int
    cap: int
    max_acres: float


def parse_drip_rules(text: str, title: str, effective: str) -> DripRules | None:
    flat = re.sub(r"\s+", " ", text)
    small = re.search(r"Small and marginal\s*\(up\s*to\s*\d+\s*acres?\)\s*[—–\-:|]?\s*(\d+)\s*%", flat, re.I)
    other = re.search(r"Other farmers\s*[—–\-:|]?\s*(\d+)\s*%", flat, re.I)
    cap = re.search(r"capped at Rs\.?\s*([\d,.\s]+?)\s*per acre", flat, re.I)
    area = re.search(r"up\s*to\s*(\d+)\s*acres?\s*per farmer", flat, re.I)
    circ = re.search(r"Circular\s+(\d{4}/DRIP/\w+)", title + " " + flat, re.I)
    if not (small and other and cap and area and circ):
        return None
    cap_digits = re.sub(r"[^\d]", "", cap.group(1))
    if not cap_digits:
        return None
    return DripRules(
        circ.group(1),
        effective,
        int(small.group(1)),
        int(other.group(1)),
        int(cap_digits),
        float(area.group(1)),
    )


class SchemesAgent:
    name = "schemes"
    domain = "schemes"

    def run(self, ctx: AgentContext) -> AgentResult:
        res = AgentResult(self.name)
        e = ctx.entities
        if is_historical_query(ctx.text):
            return self.history(ctx, res)
        if e.has("application") and ctx.target_farmer:
            return self.applications(ctx, res)
        return self.drip_amount(ctx, res)

    def _rules(self, ctx: AgentContext, doc_id: str) -> DripRules | None:
        meta = ctx.docs.meta(doc_id)
        return parse_drip_rules(ctx.docs.full_text(doc_id), meta["title"], str(meta["effective_from"]))

    def drip_amount(self, ctx: AgentContext, res: AgentResult) -> AgentResult:
        rules = self._rules(ctx, POLICY["drip"])
        if rules is None:                                  # never guess subsidy numbers
            res.action = "escalate"
            res.say("not_understood")
            return res
        res.facts["drip_rules"] = rules.__dict__
        cite_doc_line(ctx, res, POLICY["drip"], r"capped at Rs")
        personal = ctx.profile is not None and (ctx.entities.has("personal") or ctx.entities.acres)
        if personal:
            category = "small_marginal" if ctx.profile["category"] in ("small", "marginal") else "other"
            pct = rules.pct_small if category == "small_marginal" else rules.pct_other
            acres = ctx.entities.acres or float(ctx.profile["land_acres"])
            eligible = min(acres, rules.max_acres)
            amount = round(pct / 100 * rules.cap * eligible)
            res.say("drip_personal", circular=rules.circular, category=CATEGORY_LABELS[category][ctx.lang],
                    pct=pct, cap=inr(rules.cap), max_acres=num(rules.max_acres), acres=num(acres),
                    eligible=num(eligible), amount=inr(amount))
            res.facts["drip_estimate"] = {"category": ctx.profile["category"], "acres": acres,
                                          "eligible_acres": eligible, "pct": pct, "amount_rs": amount}
            res.cite("farmers.csv", "table", f"{ctx.profile['farmer_id']} category/land_acres")
        else:
            res.say("drip_general", circular=rules.circular, effective=rules.effective,
                    pct_small=rules.pct_small, pct_other=rules.pct_other, cap=inr(rules.cap),
                    max_acres=num(rules.max_acres))
        res.cite("schemes.csv", "table", "SCH-DRIP current_document")
        return res

    def history(self, ctx: AgentContext, res: AgentResult) -> AgentResult:
        old = self._rules(ctx, POLICY["drip_old"])
        new = self._rules(ctx, POLICY["drip"])
        if old is None or new is None:
            res.action = "escalate"
            res.say("not_understood")
            return res
        res.say("drip_history", circular=old.circular, effective=old.effective, new_circular=new.circular,
                pct_small=old.pct_small, pct_other=old.pct_other, cap=inr(old.cap),
                max_acres=num(old.max_acres), superseded=term("superseded", ctx.lang))
        res.facts["drip_rules_2025"] = old.__dict__
        res.action = "answer"
        cite_doc(ctx, res, POLICY["drip_old"], "1. Subsidy rates (OCR, superseded)")
        cite_doc_line(ctx, res, POLICY["drip"], r"replaces Circular")
        return res

    def applications(self, ctx: AgentContext, res: AgentResult) -> AgentResult:
        apps = ctx.repo.get_subsidy_applications(ctx.target_farmer)
        if not apps:
            res.say("no_application")
            res.cite("subsidy_applications.csv", "table", f"farmer {ctx.target_farmer}")
            return res
        schemes = {s["scheme_id"]: s["name"] for s in ctx.reference("schemes")}
        for a in apps:
            res.say("application_status", application_id=a["application_id"],
                    scheme=schemes.get(a["scheme_id"], a["scheme_id"]), area=num(a["area_acres"]),
                    applied_on=iso(a["applied_on"]), status=status(a["status"], ctx.lang),
                    note=a["note"] or "-")
            res.facts[a["application_id"]] = {"status": a["status"], "subsidy_rs": a["subsidy_rs"],
                                              "note": a["note"]}
            if a["status"] == "approved" and a["subsidy_rs"]:
                res.say("application_amount", amount=inr(a["subsidy_rs"]))
                cite_doc_line(ctx, res, POLICY["drip"], r"after the installation check")
            elif a["status"] == "documents_pending":
                res.say("application_docs")
                cite_doc_line(ctx, res, POLICY["drip"], r"Land record")
        res.cite("subsidy_applications.csv", "table", ", ".join(a["application_id"] for a in apps))
        return res
