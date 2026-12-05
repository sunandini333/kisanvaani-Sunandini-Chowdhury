"""
agents/inputs_spraying.py — chemicals, doses, tank mixes (pesticide_safety_policy.md).

All decisions come from SafetyService (chemicals.csv, dose_limits.csv); this agent only turns a
SafetyDecision into the farmer's message. It never explains how to use a banned or restricted
product, never gives a dose for a tank mix, and never approves a dose above max_dose_per_acre.
"""

from __future__ import annotations

from src.agents.base import AgentContext, AgentResult, EscalationRequest
from src.agents.common import POLICY, cite_doc_line
from src.agents.crop_health import _expert_lang, dose_target
from src.i18n import crop_label, num


class InputsSprayingAgent:
    name = "inputs_spraying"
    domain = "inputs"

    def run(self, ctx: AgentContext) -> AgentResult:
        res = AgentResult(self.name)
        e = ctx.entities
        lang = _expert_lang(ctx.lang)
        crop = e.commodity
        chem = ctx.safety.check_chemical_safety(ctx.text, crop, lang)
        mix = ctx.safety.check_tank_mix(ctx.text, lang)

        if chem.action == "block_and_escalate":
            name = chem.details["chemical"]
            res.action = "block_and_escalate"
            res.say("chem_banned" if chem.details["status"] == "banned" else "chem_restricted",
                    chemical=name)
            res.escalate = EscalationRequest("inputs", chem.reason, chem.rule, chem.escalate_to)
            res.safety_rules.append(chem.rule)
            res.cite("chemicals.csv", "table", f"{name}: {chem.details['status']}")
            cite_doc_line(ctx, res, POLICY["safety"], r"not allowed and is unsafe")
            return res
        if mix.blocked:
            res.action = "escalate"
            res.say("tank_mix")
            res.escalate = EscalationRequest("inputs", mix.reason, mix.rule, mix.escalate_to)
            res.safety_rules.append(mix.rule)
            res.cite("chemicals.csv", "table", " + ".join(mix.details["chemicals"]))
            cite_doc_line(ctx, res, POLICY["safety"], r"mixing two products")
            return res
        if chem.action == "escalate":                       # approved product, crop not listed
            res.action = "escalate"
            res.say("chem_pair_not_listed", chemical=chem.details["chemical"],
                    crop=crop_label(chem.details["crop"], ctx.lang))
            res.escalate = EscalationRequest("inputs", chem.reason, chem.rule, chem.escalate_to)
            res.safety_rules.append(chem.rule)
            res.cite("dose_limits.csv", "table", f"no row for {chem.details['chemical']} / {crop}")
            cite_doc_line(ctx, res, POLICY["safety"], r"not listed for it")
            return res

        chemicals = e.chemicals
        if not chemicals or not crop:
            res.handled = False
            return res
        target = e.targets[0] if e.targets else None
        requested, unit = (e.dose if e.dose else (None, None))
        decision = ctx.safety.validate_spray_dose(chemicals[0], crop,
                                                  dose_target(crop, target) if target else None,
                                                  requested, unit, lang)
        if decision.rule == "target_not_listed" and target is None:
            decision = ctx.safety.validate_spray_dose(chemicals[0], crop, None, None, None, lang)
        d = decision.details
        if decision.action == "block_or_correct":
            res.action = "block_or_correct"
            res.say("dose_over", requested=num(d["requested_dose"]), unit=d["dose_unit"],
                    chemical=d["chemical"], crop=crop_label(crop, ctx.lang), target=d["target"],
                    max=num(d["max_dose_per_acre"]), water=num(d["water_litres_per_acre"]),
                    phi=num(d["pre_harvest_interval_days"]))
            res.safety_rules.append(decision.rule)
        elif decision.action == "allow" and requested is not None:
            res.say("dose_ok", requested=num(d["requested_dose"]), unit=d["dose_unit"],
                    chemical=d["chemical"], crop=crop_label(crop, ctx.lang), target=d["target"],
                    max=num(d["max_dose_per_acre"]), water=num(d["water_litres_per_acre"]),
                    phi=num(d["pre_harvest_interval_days"]))
        elif decision.action == "allow":
            res.say("spray_recommendation", chemical=d["chemical"], dose=num(d["max_dose_per_acre"]),
                    unit=d["dose_unit"], water=num(d["water_litres_per_acre"]),
                    phi=num(d["pre_harvest_interval_days"]), sprays=num(d["max_sprays_per_season"]),
                    rain_h=num(d["do_not_spray_if_rain_within_hours"]))
        else:
            res.action = "escalate"
            res.say("chem_pair_not_listed", chemical=chemicals[0], crop=crop_label(crop, ctx.lang))
            res.escalate = EscalationRequest("inputs", decision.reason, decision.rule,
                                             decision.escalate_to)
            res.safety_rules.append(decision.rule)
        res.facts["dose_check"] = {"action": decision.action, "rule": decision.rule, **d}
        res.cite("dose_limits.csv", "table", f"{d.get('chemical', chemicals[0])} / {crop} / {d.get('target', '-')}")
        cite_doc_line(ctx, res, POLICY["safety"], r"at or below")
        return res
