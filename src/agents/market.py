"""
agents/market.py — mandi prices, 30-day trends and cooperative procurement rates.

Sources: feeds/prices_latest.json (live), mandi_prices.csv (30-day table), msp_procurement.csv.
Rules (DATA_QUALITY F1/F2/S9):
  * "today's price" comes from the live feed record; a stale record is shown with its own date
    and a caveat, never as today's price, and is never silently replaced by the table.
  * with no feed record, the newest table row is used with its date.
  * trends come only from the 30-day table; no future price is ever promised.
  * a crop the cooperative does not procure has no procurement rate (never "Rs 0").
"""

from __future__ import annotations

from datetime import timedelta

from src import data_hygiene as dh
from src.agents.base import AgentContext, AgentResult
from src.agents.common import as_date, iso, place_district
from src.i18n import crop_label, inr, term

TREND_DAYS = 30


class MarketAgent:
    name = "market"
    domain = "market"

    def run(self, ctx: AgentContext, mode: str = "price") -> AgentResult:
        res = AgentResult(self.name)
        e = ctx.entities
        if e.has("procurement") and e.commodity:
            return self._procurement(ctx, res, e.commodity)
        if not e.commodity:
            res.say("ask_commodity")
            res.confidence = 0.5
            return res
        mandis = self.mandis_for(ctx, e.commodity)
        if not mandis:
            res.say("no_price", commodity=crop_label(e.commodity, ctx.lang),
                    mandi=", ".join(e.places) or "-")
            return res
        speculation = ctx.safety.check_financial_or_policy_guardrail(ctx.text)
        if mode == "sell_or_store":
            for mandi in mandis:
                self._today(ctx, res, mandi, e.commodity)
                self._trend(ctx, res, mandi, e.commodity)
        elif speculation.rule == "price_speculation":
            res.action = "answer_with_caveat"
            res.safety_rules.append(speculation.rule)
            self._trend(ctx, res, mandis[0], e.commodity)
            res.say("no_price_promise")
        else:
            self._today(ctx, res, mandis[0], e.commodity)
        return res

    # ---- helpers ----------------------------------------------------------------------
    @staticmethod
    def mandis_for(ctx: AgentContext, commodity: str) -> list[str]:
        """Mandis trading `commodity`: the named mandi, else mandis in the named / own district."""
        rows = [r for r in ctx.reference("mandi_prices") if r["commodity"] == commodity]
        all_mandis = sorted({r["mandi"] for r in rows})
        for place in ctx.entities.places:
            if place in all_mandis:
                return [place]
        districts = [place_district(ctx, p) for p in ctx.entities.places]
        if ctx.profile and ctx.profile.get("district"):
            districts.append(ctx.profile["district"])
        districts.append(ctx.auth.district)
        for district in districts:
            in_district = sorted({r["mandi"] for r in rows if r["district"] == district})
            if in_district:
                return in_district
        return all_mandis[:3]

    def _table_rows(self, ctx: AgentContext, mandi: str, commodity: str) -> list[dict]:
        rows = [r for r in ctx.reference("mandi_prices")
                if r["mandi"] == mandi and r["commodity"] == commodity]
        return sorted(rows, key=lambda r: iso(r["date"]))

    def _today(self, ctx: AgentContext, res: AgentResult, mandi: str, commodity: str) -> None:
        decision = ctx.safety.check_market_feed_freshness(mandi, commodity)
        label = crop_label(commodity, ctx.lang)
        if decision.rule in ("price_fresh", "stale_price"):
            d = decision.details
            params = dict(commodity=label, mandi=mandi, date=d["date"], modal=inr(d["modal_price"]),
                          min=inr(d["min_price"]), max=inr(d["max_price"]))
            res.cite("feeds/prices_latest.json", "feed", f"{mandi}/{commodity} dated {d['date']}")
            res.facts[f"{mandi}:{commodity}"] = {k: d[k] for k in ("date", "modal_price", "min_price",
                                                                    "max_price")}
            if decision.rule == "stale_price":
                res.action = "answer_with_caveat"
                res.safety_rules.append("stale_price")
                res.say("price_stale", age=d["age_days"], **params)
                return
            table = [r for r in self._table_rows(ctx, mandi, commodity) if iso(r["date"]) == d["date"]]
            if table and table[0]["modal_price"] == d["modal_price"]:
                res.cite("mandi_prices.csv", "table", f"{d['date']} {mandi} {commodity}")
            res.say("price_today", **params)
            return
        rows = self._table_rows(ctx, mandi, commodity)
        if not rows:
            res.say("no_price", commodity=label, mandi=mandi)
            return
        row = rows[-1]
        res.cite("mandi_prices.csv", "table", f"{iso(row['date'])} {mandi} {commodity}")
        params = dict(commodity=label, mandi=mandi, date=iso(row["date"]), modal=inr(row["modal_price"]),
                      min=inr(row["min_price"]), max=inr(row["max_price"]))
        if dh.is_stale_record({"date": iso(row["date"])}):
            res.action = "answer_with_caveat"
            res.say("price_stale", age=dh.record_age_days({"date": iso(row["date"])}), **params)
        else:
            res.say("price_today", **params)

    def _trend(self, ctx: AgentContext, res: AgentResult, mandi: str, commodity: str) -> None:
        start_day = ctx.today - timedelta(days=TREND_DAYS - 1)
        rows = [r for r in self._table_rows(ctx, mandi, commodity) if as_date(r["date"]) >= start_day]
        if len(rows) < 2:
            return
        first, last = rows[0], rows[-1]
        change = (last["modal_price"] - first["modal_price"]) / first["modal_price"]
        direction = "rising" if change > 0.02 else "falling" if change < -0.02 else "flat"
        res.say("price_trend", mandi=mandi, start=inr(first["modal_price"]), start_date=iso(first["date"]),
                end=inr(last["modal_price"]), end_date=iso(last["date"]),
                direction=term(direction, ctx.lang))
        res.facts[f"trend:{mandi}:{commodity}"] = {
            "from": {"date": iso(first["date"]), "modal_price": first["modal_price"]},
            "to": {"date": iso(last["date"]), "modal_price": last["modal_price"]},
            "direction": direction}
        res.cite("mandi_prices.csv", "table",
                 f"trend {mandi} {commodity} {iso(first['date'])}..{iso(last['date'])} ({len(rows)} rows)")

    def _procurement(self, ctx: AgentContext, res: AgentResult, commodity: str) -> AgentResult:
        rows = [r for r in ctx.reference("msp_procurement") if r["commodity"] == commodity]
        if not rows:
            res.say("no_price", commodity=crop_label(commodity, ctx.lang), mandi="cooperative")
            return res
        row = rows[0]
        res.cite("msp_procurement.csv", "table", f"{commodity} {row['season']}")
        res.facts[f"procurement:{commodity}"] = {k: row[k] for k in (
            "season", "msp_rs_per_quintal", "coop_procurement_rate_rs_per_quintal", "coop_procures")}
        params = dict(commodity=crop_label(commodity, ctx.lang), season=row["season"],
                      msp=inr(row["msp_rs_per_quintal"]))
        if str(row["coop_procures"]).lower() == "yes" and row["coop_procurement_rate_rs_per_quintal"]:
            res.say("msp_procures", rate=inr(row["coop_procurement_rate_rs_per_quintal"]), **params)
        else:
            res.say("msp_no_procure", **params)
        return res
