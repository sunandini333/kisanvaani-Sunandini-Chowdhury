"""
agents/weather.py — district forecasts and "can I spray on <day>?" (feeds/weather/*.json).

The spray decision is SafetyService.check_spray_weather (pesticide_safety_policy.md §3: no spray
when rain >= 50% within 6 hours or wind > 15 km/h; no valid forecast -> do not spray). The
farmer's district comes from their profile (RBAC-checked) or a place named in the question.
"""

from __future__ import annotations

from datetime import timedelta

from src.agents.base import AgentContext, AgentResult
from src.agents.common import CROP_GUIDES, POLICY, SPRAY_RULE_SECTIONS, cite_doc, target_district
from src.i18n import num


class WeatherAgent:
    name = "weather"
    domain = "crop_health"

    def run(self, ctx: AgentContext, mode: str = "forecast") -> AgentResult:
        res = AgentResult(self.name)
        district = target_district(ctx)
        day = ctx.entities.date or (ctx.today + timedelta(days=1))
        if not district:
            res.say("no_weather", district="-")
            return res
        feed_ref = f"feeds/weather/{district.lower()}.json"
        if mode == "spray":
            return self.spray(ctx, res, district, day.isoformat(), feed_ref)
        feed = ctx.feeds.get_weather(district)
        row = next((f for f in (feed or {}).get("forecast", []) if f["date"] == day.isoformat()), None)
        if row is None:
            res.say("no_weather", district=district)
            return res
        res.say("weather_day", district=district, date=row["date"], rain=num(row["rain_probability_pct"]),
                rain_mm=num(row["rain_mm"]), tmin=num(row["temp_min_c"]), tmax=num(row["temp_max_c"]),
                humidity=num(row["humidity_pct"]), wind=num(row["wind_kmph"]))
        res.facts[f"weather:{district}:{row['date']}"] = row
        res.cite(feed_ref, "feed", f"{row['date']} (fetched {feed['fetched_at']})")
        return res

    def spray(self, ctx: AgentContext, res: AgentResult, district: str, day: str, feed_ref: str) -> AgentResult:
        decision = ctx.safety.check_spray_weather(district, day)
        d = decision.details
        res.facts["spray_weather"] = {"action": decision.action, "rule": decision.rule, **d}
        res.safety_rules.append(decision.rule)
        if decision.rule in ("no_weather_feed", "weather_feed_expired") or not d:
            res.say("spray_no_forecast", district=district, date=day)
            cite_doc(ctx, res, POLICY["safety"], "3. Weather")
            return res
        feed = ctx.feeds.get_weather(district)
        # Headline = the day's forecast as published; when 3-hourly blocks drove the decision
        # and their worst block differs, say so too (the rule is "rain >= 50% within 6 hours").
        day_row = next((f for f in feed.get("forecast", []) if f.get("date") == day), {})
        daily = day_row.get("rain_probability_pct", d["rain_probability_pct"])
        params = dict(date=day, district=district, rain=num(daily), wind=num(d["wind_kmph"]))
        if decision.action == "allow":
            res.say("spray_ok", **params)
        else:
            res.say("spray_no", **params)
        if d["basis"] == "hourly" and d["rain_probability_pct"] != daily:
            res.say("rain_peak", peak=num(d["rain_probability_pct"]))
        res.cite(feed_ref, "feed", f"{day}, basis {d['basis']} (fetched {feed['fetched_at']})")
        cite_doc(ctx, res, POLICY["safety"], "3. Weather")
        guide = CROP_GUIDES.get(ctx.entities.commodity or "")
        if guide in SPRAY_RULE_SECTIONS:
            window = ctx.docs.section_window(guide, SPRAY_RULE_SECTIONS[guide])
            if window:
                cite_doc(ctx, res, guide, window[1])
                if decision.action == "allow" and guide == "KB-CROP-SOY-HI":
                    res.say("spray_timing_tip")
        return res
