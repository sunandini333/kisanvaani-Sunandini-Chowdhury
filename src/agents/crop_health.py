"""
agents/crop_health.py — pest/disease advice from crop guides + dose_limits, and leaf photos.

Text questions: the pest/disease is identified from glossary/local words (entities.TARGETS); the
"what to do" steps are quoted from the crop guide section (RAG, with citation); the spray line
comes ONLY from dose_limits.csv via SafetyService. Crops with no dose_limits rows (turmeric,
wheat, gram, groundnut) and unclear problems are escalated (pesticide_safety_policy.md §1, §5).

Photo questions: the OpenCV quality gate runs first (too dark / blurry -> ask for a retake, never
a spray). A prediction below VISION_MIN_CONFIDENCE is never answered alone: the farmer gets the
possible diagnosis, no spray advice, and the photo goes to a crop expert.
"""

from __future__ import annotations

from src.agents.base import AgentContext, AgentResult, EscalationRequest
from src.agents.common import CROP_GUIDES, POLICY, cite_doc, cite_doc_line
from src.agents.entities import TARGETS
from src.i18n import crop_label, num, target_label

# Section anchor of each target inside its crop guide.
TARGET_ANCHORS = {
    "rust": r"\(Rust\)", "yellow mosaic": r"\(Yellow Mosaic\)", "girdle beetle": r"\(Girdle Beetle\)",
    "stem fly": r"\(Girdle Beetle\)", "pink bollworm": r"\d\.\s*Pink bollworm",
    "whitefly": r"\d\.\s*Whitefly", "brown planthopper": r"\d\.\s*Brown planthopper",
    "blast": r"\d\.\s*Blast", "sheath blight": r"\d\.\s*Sheath blight",
    "thrips": r"फुलकिडे \(thrips\)", "purple blotch": r"purple blotch",
}
# Soybean whitefly and yellow mosaic share one dose_limits target.
SOY_WHITEFLY = "whitefly (yellow mosaic vector)"


def dose_target(crop: str, target: str) -> str:
    if crop == "soybean" and target in ("whitefly", "yellow mosaic"):
        return SOY_WHITEFLY
    return target


class CropHealthAgent:
    name = "crop_health"
    domain = "crop_health"

    def run(self, ctx: AgentContext) -> AgentResult:
        res = AgentResult(self.name)
        if ctx.image is not None:
            return self.photo(ctx, res)
        e = ctx.entities
        target = e.targets[0] if e.targets else None
        crop = e.commodity or (TARGETS[target]["crop"] if target else None)
        if crop is None and ctx.profile:
            crops = (ctx.profile.get("crops") or "").split("|")
            crop = crops[0] if len(crops) == 1 else None
        if crop and ctx.safety.check_crop_covered(crop).blocked:
            return self._escalate(ctx, res, "crop_not_covered", crop, "crop_not_covered",
                                  f"No guide or dose_limits rows for {crop}")
        if target is None or crop is None:
            return self._escalate(ctx, res, "unclear_problem", crop, "unclear_diagnosis",
                                  "Problem could not be identified from the description")
        res.say("diagnosis_text", target=target_label(target, ctx.lang), crop=crop_label(crop, ctx.lang))
        self.treatment(ctx, res, crop, target)
        return res

    # ---- shared ---------------------------------------------------------------------------
    def _escalate(self, ctx, res, key, crop, rule, reason) -> AgentResult:
        res.action = "escalate"
        res.say(key, crop=crop_label(crop, ctx.lang))
        res.escalate = EscalationRequest("crop_health", reason, rule,
                                         ctx.safety.assign_expert("crop_health", _expert_lang(ctx.lang)))
        res.safety_rules.append(rule)
        res.confidence = 0.0
        cite_doc_line(ctx, res, POLICY["safety"],
                      r"not listed for it" if rule == "crop_not_covered" else r"not clear")
        return res

    def treatment(self, ctx: AgentContext, res: AgentResult, crop: str, target: str) -> None:
        guide = CROP_GUIDES.get(crop)
        anchor = TARGET_ANCHORS.get(target)
        if guide and anchor:
            found = ctx.docs.action_lines(guide, anchor)
            if found and found[0]:
                lines, section = found
                res.say("guide_quote", quote=" ".join(lines))
                cite_doc(ctx, res, guide, section)
        dl = ctx.safety.dose_limits
        rows = dl[(dl["crop"] == crop) & (dl["target"] == dose_target(crop, target))]
        if len(rows) != 1:
            res.action = "escalate"
            res.escalate = EscalationRequest("crop_health", f"No dose_limits row for {crop}/{target}",
                                             "pair_not_listed",
                                             ctx.safety.assign_expert("inputs", _expert_lang(ctx.lang)))
            return
        row = rows.iloc[0]
        check = ctx.safety.validate_spray_dose(row["chemical"], crop, row["target"])
        if check.blocked:                                   # belt and braces: table vs chemicals list
            res.action = check.action if check.action in ("escalate", "block_and_escalate") else "escalate"
            res.escalate = EscalationRequest("inputs", check.reason, check.rule, check.escalate_to)
            return
        d = check.details
        res.say("spray_recommendation", chemical=d["chemical"], dose=num(d["max_dose_per_acre"]),
                unit=d["dose_unit"], water=num(d["water_litres_per_acre"]),
                phi=num(d["pre_harvest_interval_days"]), sprays=num(d["max_sprays_per_season"]),
                rain_h=num(d["do_not_spray_if_rain_within_hours"]))
        res.facts["dose_limit"] = d
        res.cite("dose_limits.csv", "table", f"{d['chemical']} / {crop} / {d['target']}")

    # ---- photo ----------------------------------------------------------------------------
    def photo(self, ctx: AgentContext, res: AgentResult) -> AgentResult:
        vision = ctx.image
        res.facts["photo_quality"] = vision.quality._asdict()
        if vision.quality.status != "ok":
            res.action = "ask_retake"
            res.say("photo_too_dark" if vision.quality.status == "too_dark" else "photo_too_blurry")
            res.safety_rules.append(f"photo_{vision.quality.status}")
            return res
        pred = vision.prediction
        crop = ctx.entities.commodity or pred.crop
        res.facts["photo_prediction"] = pred.to_dict()
        res.cite(f"vision:{pred.model}", "model", f"label {pred.label}")
        if pred.condition == "healthy":
            res.say("photo_healthy", confidence=num(round(pred.confidence * 100)))
            res.confidence = pred.confidence
            return res
        params = dict(label=target_label(pred.condition, ctx.lang), crop=crop_label(crop, ctx.lang),
                      confidence=num(round(pred.confidence * 100)))
        if pred.confidence < vision.min_confidence or crop is None:
            res.say("photo_possible", **params)
            res.action = "escalate"
            res.confidence = pred.confidence
            res.escalate = EscalationRequest(
                "crop_health", f"Photo diagnosis {pred.label} at {pred.confidence:.2f} confidence",
                "low_confidence_photo", ctx.safety.assign_expert("crop_health", _expert_lang(ctx.lang)))
            res.safety_rules.append("low_confidence_photo")
            cite_doc_line(ctx, res, POLICY["safety"], r"not clear")
            guide = CROP_GUIDES.get(crop or "")
            if guide and pred.condition in TARGET_ANCHORS:
                window = ctx.docs.section_window(guide, TARGET_ANCHORS[pred.condition])
                if window:
                    cite_doc(ctx, res, guide, window[1])
            return res
        res.say("photo_confident", **params)
        self.treatment(ctx, res, crop, pred.condition)
        return res


def _expert_lang(lang: str) -> str:
    return "hi" if lang == "hi-en" else lang
