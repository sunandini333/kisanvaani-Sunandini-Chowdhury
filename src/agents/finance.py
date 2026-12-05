"""
agents/finance.py — KCC loans, member account (ledger), order debits and insurance claims.

Every private read goes through SecureRepository, so src/rbac.py decides who may see what:
a farmer sees only their own rows, a field officer only farmers of their district, an expert
only with an open ticket. A PermissionError propagates to the orchestrator, which refuses.

Rules: kcc_loan_guide.md §5 (state limit/outstanding/due/overdue, explain interest; no new loans,
waivers, or other members' details), crop_insurance_claims_guide.docx §5 (no amount before
approval), member_payments_policy.pdf §2 ("payment pending release").
"""

from __future__ import annotations

from src.agents.base import AgentContext, AgentResult
from src.agents.common import POLICY, cite_doc_line, iso, truthy
from src.i18n import crop_label, inr, num, status, term


class FinanceAgent:
    name = "finance"
    domain = "finance"

    def run(self, ctx: AgentContext, mode: str | None = None) -> AgentResult:
        res = AgentResult(self.name)
        if not ctx.target_farmer:
            res.say("need_farmer_id")
            return res
        e = ctx.entities
        if mode is None:
            if e.has("debit") and (e.has("account") or e.items):
                mode = "order_debit"
            elif e.has("insurance"):
                mode = "insurance"
            elif e.has("loan"):
                mode = "loan"
            elif e.has("account"):
                mode = "ledger"
            else:
                mode = "loan"
        return getattr(self, mode)(ctx, res)

    # ---- loans ---------------------------------------------------------------------------
    def loan(self, ctx: AgentContext, res: AgentResult, interest: bool | None = None) -> AgentResult:
        loans = ctx.repo.get_loans(ctx.target_farmer)
        if not loans:
            res.say("no_loan")
            res.cite("loans.csv", "table", f"farmer {ctx.target_farmer}")
            return res
        interest = ctx.entities.has("interest") if interest is None else interest
        for loan in loans:
            params = dict(loan_type=loan["type"], loan_id=loan["loan_id"],
                          amount=inr(loan["next_due_amount_rs"]), date=iso(loan["next_due_date"]),
                          outstanding=inr(loan["outstanding_rs"]))
            res.facts[loan["loan_id"]] = {k: (iso(loan[k]) if k == "next_due_date" else loan[k]) for k in (
                "status", "days_overdue", "next_due_date", "next_due_amount_rs", "outstanding_rs",
                "interest_rate_pct", "prompt_repayment_rate_pct")}
            if loan["status"] == "overdue":
                res.say("loan_overdue", days=num(loan["days_overdue"]), **params)
            else:
                res.say("loan_regular", status=status(loan["status"], ctx.lang), **params)
            if interest:
                res.say("loan_interest", date=iso(loan["next_due_date"]),
                        prompt=num(loan["prompt_repayment_rate_pct"]), std=num(loan["interest_rate_pct"]))
        res.cite("loans.csv", "table", ", ".join(l["loan_id"] for l in loans))
        cite_doc_line(ctx, res, POLICY["kcc"], r"on or before" if interest else r"next due date and amount")
        return res

    # ---- member account --------------------------------------------------------------------
    def ledger(self, ctx: AgentContext, res: AgentResult) -> AgentResult:
        rows = ctx.repo.get_ledger(ctx.target_farmer)
        if not rows:
            res.say("no_ledger")
            return res
        last = rows[-1]
        res.say("ledger_balance", balance=inr(last["member_account_balance_rs"]), date=iso(last["date"]))
        res.facts["balance"] = {"member_account_balance_rs": last["member_account_balance_rs"],
                                "as_of": iso(last["date"]), "txn_id": last["txn_id"]}
        pending = [r for r in rows if truthy(r.get("is_pending_release"))]
        for p in pending:
            res.say("ledger_pending", amount=inr(p["amount_rs"]), description=p["description"],
                    date=iso(p["date"]))
            res.facts[p["txn_id"]] = {"amount_rs": p["amount_rs"], "pending_release": True}
        res.cite("ledger.csv", "table", ", ".join([last["txn_id"], *[p["txn_id"] for p in pending
                                                                      if p is not last]]))
        cite_doc_line(ctx, res, POLICY["payments"], r"payment pending release")
        return res

    # ---- order debit (orders + ledger, strict reference match) ---------------------------------
    def order_debit(self, ctx: AgentContext, res: AgentResult) -> AgentResult:
        orders = {o["order_id"]: o for o in ctx.repo.get_orders(ctx.target_farmer)}
        if ctx.entities.items:
            orders = {k: o for k, o in orders.items() if o["item_id"] in ctx.entities.items}
        active = [o for o in orders.values() if o["status"] != "delivered"] or list(orders.values())
        recon = {r["order_id"]: r for r in ctx.repo.get_order_reconciliation(ctx.target_farmer)}
        if not active:
            res.say("no_orders")
            return res
        active.sort(key=lambda o: (o["order_id"] not in recon or recon[o["order_id"]]["txn_id"] is None,
                                   o["order_id"]))
        o = active[0]
        r = recon.get(o["order_id"])
        if r and r["txn_id"]:
            res.say("order_debit", amount=inr(abs(r["ledger_amount_rs"])), date=iso(r["ledger_date"]),
                    order_id=o["order_id"], status=status(o["status"], ctx.lang),
                    member_credit=term("member_credit", ctx.lang))
            res.facts[o["order_id"]] = {"order_status": o["status"], "ledger_txn": r["txn_id"],
                                        "ledger_amount_rs": r["ledger_amount_rs"],
                                        "payment_mode": o["payment_mode"]}
            res.cite("ledger.csv", "table", f"{r['txn_id']} reference {o['order_id']}")
        else:
            res.say("order_no_debit", order_id=o["order_id"], mode=o["payment_mode"])
        if o["status"] != "delivered":
            res.say("order_expected", date=iso(o["expected_delivery"]))
        res.cite("orders.csv", "table", o["order_id"])
        cite_doc_line(ctx, res, POLICY["ordering"], r"Member credit")
        return res

    # ---- insurance ----------------------------------------------------------------------
    def insurance(self, ctx: AgentContext, res: AgentResult) -> AgentResult:
        claims = ctx.repo.get_insurance_claims(ctx.target_farmer)
        if not claims:
            res.say("no_claim")
            cite_doc_line(ctx, res, POLICY["insurance"], r"within 72 hours")
            return res
        for c in claims[:2]:
            params = dict(claim_id=c["claim_id"], crop=crop_label(c["crop"], ctx.lang), season=c["season"],
                          status=status(c["status"], ctx.lang))
            res.facts[c["claim_id"]] = {"status": c["status"], "approved_amount_rs": c["approved_amount_rs"],
                                        "paid_on": iso(c["paid_on"]) if c["paid_on"] else None}
            if c["status"] == "paid":
                res.say("claim_paid", amount=inr(c["approved_amount_rs"]), date=iso(c["paid_on"]), **params)
            elif c["status"] == "approved":
                res.say("claim_approved", amount=inr(c["approved_amount_rs"]), **params)
            elif c["status"] == "rejected":
                res.say("claim_rejected", reason=c["rejection_reason"] or "-", **params)
            else:                                           # submitted / under_survey: no amount
                res.say("claim_in_progress", **params)
        res.cite("insurance_claims.csv", "table", ", ".join(c["claim_id"] for c in claims[:2]))
        cite_doc_line(ctx, res, POLICY["insurance"], r"must not promise an amount")
        return res
