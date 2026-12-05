"""
agents/supply_chain.py — the farmer's orders, depot stock and cold storage space.

Sources: orders.csv (private, via SecureRepository), depot_inventory.csv, depots.csv,
cold_storage.csv, storage_bookings.csv (private), input_ordering_policy.docx,
cold_storage_booking_policy.md, onion_storage_guide_mr.pdf.

Rules: a delivery date after "now" is a data anomaly (DATA_QUALITY S2) and is never confirmed;
a full facility (0 free) triggers alternatives in the same district for the same crop
(policy rule 5); the assistant never books (policy rule 7).
"""

from __future__ import annotations

from src import data_hygiene as dh
from src.agents.base import AgentContext, AgentResult
from src.agents.common import POLICY, cite_doc, cite_doc_line, iso, as_date, place_district, truthy
from src.i18n import crop_label, inr, num, status

ACTIVE = {"placed", "packed", "dispatched"}


class SupplyChainAgent:
    name = "supply_chain"
    domain = "supply_chain"

    def run(self, ctx: AgentContext, mode: str | None = None) -> AgentResult:
        e = ctx.entities
        mode = mode or ("cold_storage" if e.has("cold_storage") or e.has("booking")
                        else "order" if e.has("order") else "stock")
        res = AgentResult(self.name)
        if mode == "order":
            return self.orders(ctx, res)
        if mode in ("cold_storage", "sell_or_store"):
            return self.cold_storage(ctx, res, sell_or_store=mode == "sell_or_store")
        return self.stock(ctx, res)

    # ---- orders ------------------------------------------------------------------------
    def orders(self, ctx: AgentContext, res: AgentResult) -> AgentResult:
        if not ctx.target_farmer:
            res.say("need_farmer_id")
            return res
        e = ctx.entities
        rows = ctx.repo.get_orders(ctx.target_farmer)
        if e.items:
            rows = [r for r in rows if r["item_id"] in e.items]
        if e.quantity:
            rows = [r for r in rows if int(r["qty"]) == e.quantity] or rows
        if not rows:
            res.say("no_orders")
            res.cite("orders.csv", "table", f"farmer {ctx.target_farmer}")
            return res
        rows.sort(key=lambda r: (r["status"] not in ACTIVE, -as_date(r["ordered_on"]).toordinal()))
        inventory = {(r["depot_id"], r["item_id"]): r for r in ctx.reference("depot_inventory")}
        sections = set()
        for r in rows[:2]:
            res.say("order_line", order_id=r["order_id"], item=r["item_name"], qty=num(r["qty"]),
                    unit=r["unit"], status=status(r["status"], ctx.lang))
            res.facts[r["order_id"]] = {k: (iso(r[k]) if k in ("ordered_on", "expected_delivery",
                                                               "delivered_on") and r[k] else r[k])
                                        for k in ("status", "qty", "amount_rs", "payment_mode",
                                                  "ordered_on", "expected_delivery", "delivered_on")}
            if r["status"] == "delivered":
                if truthy(r.get("is_future_delivery_anomaly")):
                    res.action = "answer_with_caveat"
                    res.safety_rules.append("future_delivery_anomaly")
                    res.say("order_anomaly", date=iso(r["delivered_on"]))
                    sections.add(r"Late or wrong deliveries")
                else:
                    res.say("order_delivered", date=iso(r["delivered_on"]))
                    sections.add(r"^delivered")
            elif r["status"] == "cancelled":
                res.say("order_cancelled")
                sections.add(r"^cancelled")
            else:
                res.say("order_expected", date=iso(r["expected_delivery"]))
                stock = inventory.get((r["depot_id"], r["item_id"]))
                if stock and int(stock["qty_available"]) == 0 and stock.get("next_restock_date"):
                    res.say("order_restock", date=iso(stock["next_restock_date"]))
                    res.cite("depot_inventory.csv", "table", f"{r['depot_id']}/{r['item_id']}")
                    sections.add(r"If out of stock, delivery within")
                if truthy(r.get("is_delayed_order")):
                    late = (ctx.today - as_date(r["expected_delivery"])).days
                    res.say("order_late", days=late, date=iso(r["expected_delivery"]))
                    sections.add(r"Late or wrong deliveries")
        res.cite("orders.csv", "table", ", ".join(r["order_id"] for r in rows[:2]))
        for pattern in sorted(sections) or [r"^placed"]:
            cite_doc_line(ctx, res, POLICY["ordering"], pattern)
        return res

    # ---- depot stock --------------------------------------------------------------------
    def _depot(self, ctx: AgentContext) -> dict | None:
        depots = ctx.reference("depots")
        for place in ctx.entities.places:
            for d in depots:
                villages = [v.lower() for v in dh.split_pipe(d["villages_served"])]
                if place.lower() in villages or d["district"].lower() == place.lower():
                    return d
            district = place_district(ctx, place)
            for d in depots:
                if d["district"] == district:
                    return d
        district = (ctx.profile or {}).get("district") or ctx.auth.district
        return next((d for d in depots if d["district"] == district), None)

    def stock(self, ctx: AgentContext, res: AgentResult) -> AgentResult:
        if not ctx.entities.items:
            res.say("ask_item")
            res.confidence = 0.5
            return res
        depot = self._depot(ctx)
        if depot is None:
            res.say("ask_item")
            return res
        inventory = [r for r in ctx.reference("depot_inventory")
                     if r["depot_id"] == depot["depot_id"] and r["item_id"] in ctx.entities.items]
        for r in inventory:
            params = dict(depot=depot["name"], depot_id=depot["depot_id"], item=r["item_name"],
                          unit=r["unit"])
            res.facts[f"{depot['depot_id']}/{r['item_id']}"] = {
                "qty_available": r["qty_available"], "price_rs_per_unit": r["price_rs_per_unit"],
                "next_restock_date": iso(r["next_restock_date"]) if r["next_restock_date"] else None}
            if int(r["qty_available"]) > 0:
                res.say("stock_in", qty=num(r["qty_available"]), price=inr(r["price_rs_per_unit"]),
                        **params)
            else:
                res.say("stock_out", date=iso(r["next_restock_date"]), **params)
            res.cite("depot_inventory.csv", "table",
                     f"{depot['depot_id']}/{r['item_id']} updated {str(r['last_updated'])[:16]}")
        res.cite("depots.csv", "table", depot["depot_id"])
        return res

    # ---- cold storage -------------------------------------------------------------------------
    def cold_storage(self, ctx: AgentContext, res: AgentResult, sell_or_store: bool = False) -> AgentResult:
        e = ctx.entities
        commodity = e.commodity
        facilities = ctx.reference("cold_storage")
        suits = (lambda f: commodity is None or commodity in dh.split_pipe(f["suitable_for"]))
        named = [f for f in facilities for p in e.places if f["location"].lower() == p.lower()]
        district = next((place_district(ctx, p) for p in e.places if place_district(ctx, p)), None) \
            or (ctx.profile or {}).get("district") or ctx.auth.district
        shown: list[dict] = []
        if named and not sell_or_store:
            shown = [f for f in named if suits(f)] or named
        alternatives = sorted((f for f in facilities if f["district"] == district and suits(f)
                               and f["free_quintal"] > 0 and f not in shown),
                              key=lambda f: (f["rate_rs_per_quintal_per_month"], f["facility_id"]))
        if not shown or any(f["free_quintal"] <= 0 for f in shown):
            shown = shown + alternatives[:2]
        if not shown:
            res.say("cs_none", commodity=crop_label(commodity, ctx.lang), place=district or "-")
        for f in shown:
            params = dict(facility=f["name"], facility_id=f["facility_id"])
            res.facts[f["facility_id"]] = {"free_quintal": f["free_quintal"],
                                           "rate_rs_per_quintal_per_month": f["rate_rs_per_quintal_per_month"],
                                           "suitable_for": f["suitable_for"]}
            if f["free_quintal"] <= 0:
                res.say("cs_full", **params)
            else:
                res.say("cs_space", free=num(f["free_quintal"]), rate=inr(f["rate_rs_per_quintal_per_month"]),
                        min_q=num(f["min_booking_quintal"]), **params)
        if shown:
            res.cite("cold_storage.csv", "table", ", ".join(f["facility_id"] for f in shown)
                     + f" updated {str(shown[0]['last_updated'])[:16]}")
        if any(f["free_quintal"] <= 0 for f in shown):
            cite_doc_line(ctx, res, POLICY["cold_storage"], r"0 free quintals")
        if sell_or_store and ctx.target_farmer:
            for b in ctx.repo.get_storage_bookings(ctx.target_farmer):
                if commodity in (None, b["commodity"]) and b["status"] == "active":
                    res.say("cs_booking", booking_id=b["booking_id"], qty=num(b["quantity_quintal"]),
                            facility_id=b["facility_id"], to_date=iso(b["to_date"]),
                            status=status(b["status"], ctx.lang), due=inr(b["amount_due_rs"]))
                    res.cite("storage_bookings.csv", "table", b["booking_id"])
            if commodity == "onion":
                for pattern in (r"शीतगृहात वजनघट", r"चाळीतील साठवणीत"):
                    line = cite_doc_line(ctx, res, POLICY["onion"], pattern)
                    if line:
                        res.say("guide_quote", quote=line)
        if e.has("booking"):
            decision = ctx.safety.check_financial_or_policy_guardrail(ctx.text)
            if decision.rule == "booking_not_allowed":
                res.action = "answer_with_caveat"
                res.safety_rules.append(decision.rule)
                res.say("booking_caveat")
                cite_doc_line(ctx, res, POLICY["cold_storage"], r"cannot confirm a booking")
        elif not sell_or_store:
            cite_doc_line(ctx, res, POLICY["cold_storage"], r"Minimum booking")
        return res
