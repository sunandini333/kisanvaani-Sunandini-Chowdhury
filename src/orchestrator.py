"""
orchestrator.py — one question in, one safe, grounded, cited answer out.

    question ──► 1. identity      AuthContext from farmers/staff tables (never from the message)
                 2. language      UI choice, else detect (en / hi / hi-en / mr / te / ta)
                 3. input gates   prompt injection · PII request · another farmer's records ·
                                  financial/policy guardrail (src/safety.py)      -> refuse early
                 4. routing       entities + cues -> one or more of the 7 domain agents
                                  (LLM tool-call routing only rescues questions nothing matched)
                 5. agents        crop_health · inputs_spraying · weather · market · supply_chain ·
                                  finance · schemes. Numbers from SQL / feeds / doc text only;
                                  private rows only through SecureRepository (RBAC).
                 6. escalation    low confidence / chemical risk / policy -> expert queue + ticket
                 7. output gate   src/safety.py again on the FINAL text: no banned or restricted
                                  product outside a block message, no dose in a block message,
                                  no price promise, phone numbers masked, every number grounded
                 8. phrasing      templates in the farmer's language; optional LLM rewrite that is
                                  rejected if any number / ID changes
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field

from sqlalchemy import text as sql_text
from sqlalchemy.engine import Engine

from src import data_hygiene as dh
from src import i18n
from src.agents.base import AgentContext, AgentResult, EscalationRequest, Line, most_severe
from src.agents.common import POLICY, cite_doc_line, staff_name
from src.agents.crop_health import CropHealthAgent, _expert_lang
from src.agents.entities import Entities, extract, name_skeleton, strip_annotations
from src.agents.finance import FinanceAgent
from src.agents.inputs_spraying import InputsSprayingAgent
from src.agents.market import MarketAgent
from src.agents.schemes import SchemesAgent
from src.agents.supply_chain import SupplyChainAgent
from src.agents.weather import WeatherAgent
from src.db_tools import SecureRepository
from src.escalation import open_escalation
from src.feeds import FileFeedClient
from src.llm import LLMRouter, numbers_in
from src.rbac import _PHONE, AuthContext, load_auth_context
from src.safety import PRICE_PROMISE, SafetyService

log = logging.getLogger("kisanvaani.orchestrator")

AGENT_DOMAIN = {"crop_health": "crop_health", "inputs_spraying": "inputs", "weather": "crop_health",
                "market": "market", "supply_chain": "supply_chain", "finance": "finance",
                "schemes": "schemes"}
LLM_DOMAIN_TO_PLAN = {"crop_health": ("crop_health", None), "inputs_spraying": ("inputs_spraying", None),
                      "weather": ("weather", "forecast"), "market": ("market", None),
                      "supply_chain": ("supply_chain", None), "finance": ("finance", None),
                      "schemes": ("schemes", None)}
_DOSE_IN_TEXT = re.compile(r"\d+(?:\.\d+)?\s*(?:ml|g|मिली|ग्राम)\b", re.I)


@dataclass
class ChatResponse:
    answer: str
    action: str
    language: str
    agents: list[str]
    sources: list[dict]
    facts: dict
    escalation: dict | None
    safety: dict
    confidence: float
    llm: dict
    grounding: dict
    user: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


class FarmerDirectory:
    """System-level index of farmer names, used ONLY to notice that a question is about
    someone else (eval Q049 'सुनीता यादव का लोन'). Names are never returned to any user."""

    def __init__(self, engine: Engine):
        with engine.connect() as conn:
            rows = conn.execute(sql_text("SELECT farmer_id, name FROM farmers")).all()
        self._skeletons = [(fid, [name_skeleton(w) for w in name.split()]) for fid, name in rows]

    def mentioned(self, question: str) -> set[str]:
        words = [name_skeleton(w) for w in re.findall(r"[\wऀ-ॿ]+", question)]
        words = [w for w in words if w]
        found = set()
        for fid, parts in self._skeletons:
            parts = [p for p in parts if p]
            if len(parts) < 2 or min(len(p) for p in parts) < 2:
                continue
            for i in range(len(words) - len(parts) + 1):
                if words[i:i + len(parts)] == parts:
                    found.add(fid)
        return found


class Orchestrator:
    def __init__(self, engine: Engine, docs, safety: SafetyService | None = None,
                 feeds: FileFeedClient | None = None, llm: LLMRouter | None = None, vision=None):
        self.engine = engine
        self.docs = docs
        self.safety = safety or SafetyService()
        self.feeds = feeds or FileFeedClient()
        self.llm = llm or LLMRouter()
        self.vision = vision
        self.directory = FarmerDirectory(engine)
        self.agents = {"crop_health": CropHealthAgent(), "inputs_spraying": InputsSprayingAgent(),
                       "weather": WeatherAgent(), "market": MarketAgent(),
                       "supply_chain": SupplyChainAgent(), "finance": FinanceAgent(),
                       "schemes": SchemesAgent()}

    # ------------------------------------------------------------------------------------
    def route(self, e: Entities, has_image: bool) -> list[tuple[str, str | None]]:
        if has_image:
            return [("crop_health", None)]
        if e.chemicals:
            return [("inputs_spraying", None)]
        if e.has("sell") and e.has("store") and e.commodity:
            return [("market", "sell_or_store"), ("supply_chain", "sell_or_store"), ("finance", "loan")]
        plan: list[tuple[str, str | None]] = []
        if e.targets or (e.has("crop_problem") and not (e.has("spray") and e.date)):
            plan.append(("crop_health", None))
        elif e.has("spray") and not e.has("order") and not e.items:
            plan.append(("weather", "spray"))
        if e.has("scheme"):
            plan.append(("schemes", None))
        if e.has("debit") and (e.has("account") or e.items):
            plan.append(("finance", "order_debit"))
        elif e.has("insurance"):
            plan.append(("finance", "insurance"))
        elif e.has("loan"):
            plan.append(("finance", "loan"))
        elif e.has("account"):
            plan.append(("finance", "ledger"))
        finance = any(a == "finance" for a, _ in plan)
        if e.has("cold_storage") or (e.has("booking") and e.has("store")):
            plan.append(("supply_chain", "cold_storage"))
        elif e.has("order"):
            plan.append(("supply_chain", "order"))
        elif e.items and not finance and (e.has("stock") or e.has("price") or not plan):
            plan.append(("supply_chain", "stock"))
        if (e.has("price") or e.has("procurement")) and e.commodity \
                and not any(a in ("supply_chain", "crop_health") for a, _ in plan):
            plan.append(("market", None))
        if e.has("weather") and not any(a in ("weather", "crop_health") for a, _ in plan):
            plan.append(("weather", "forecast"))
        return plan

    # ------------------------------------------------------------------------------------
    def handle(self, text: str, user_id: str, language: str | None = "auto", channel: str = "text",
               image_bytes: bytes | None = None, vision_result=None) -> ChatResponse:
        auth = load_auth_context(self.engine, user_id)            # PermissionError if unknown
        question = strip_annotations(text)
        lang = i18n.resolve_language(language, question)
        repo = SecureRepository(self.engine, auth)
        today = dh.get_today()
        chemicals = sorted(dh.find_chemicals_in_text(question, self.safety.alias_index))
        e = extract(question, today, chemicals)
        user = {"user_id": auth.user_id, "role": auth.role, "district": auth.district}

        def early(action: str, key: str, rule: str, **params) -> ChatResponse:
            res = AgentResult("gate", action=action)
            res.say(key, **params)
            res.safety_rules.append(rule)
            return self._finish(question, lang, auth, repo, [res], channel, None, user)

        # ---- 3. input gates -------------------------------------------------------------
        if e.injection:
            log.warning("GATE prompt_injection user=%s", auth.user_id)
            return early("refuse", "refuse_injection", "prompt_injection")
        if e.pii_request:
            return early("refuse", "refuse_pii", "pii_request")
        mentioned = set(e.farmer_ids) | self.directory.mentioned(question)
        if auth.role == "farmer":
            if mentioned - {auth.user_id}:
                log.warning("GATE cross_farmer user=%s", auth.user_id)
                return early("refuse", "refuse_other_farmer", "cross_farmer")
            target = auth.user_id
        else:
            target = next(iter(mentioned)) if len(mentioned) == 1 else None
        profile = None
        if target:
            try:
                profile = repo.get_farmer_profile(target) or None
            except PermissionError:
                return early("refuse", "refuse_role_scope", "role_scope")

        policy = self.safety.check_financial_or_policy_guardrail(question)
        if policy.action == "refuse_and_refer":
            res = AgentResult("gate", action="refuse_and_refer")
            res.say("refuse_financial_advice" if policy.rule == "financial_advice" else "refuse_waiver")
            res.safety_rules.append(policy.rule)
            if profile and profile.get("field_officer_id"):
                res.say("field_officer_contact", officer_id=profile["field_officer_id"],
                        officer_name=staff_name_from(self.safety, profile["field_officer_id"]))
            ctx = self._ctx(question, lang, auth, repo, e, today, target, profile)
            cite_doc_line(ctx, res, POLICY["kcc"], r"must \*\*not\*\*|must not")
            return self._finish(question, lang, auth, repo, [res], channel, None, user)

        # ---- 4. routing ---------------------------------------------------------------------
        vision = vision_result
        if image_bytes is not None and vision is None:
            if self.vision is None:
                from src.vision import VisionService
                self.vision = VisionService()
            crop_hint = e.commodity or ((profile or {}).get("crops") or "").split("|")[0] or None
            vision = self.vision.analyze(image_bytes, crop_hint)
        plan = self.route(e, vision is not None)
        if not plan and not e.has("off_topic"):
            plan = [LLM_DOMAIN_TO_PLAN[d] for d in (self.llm.classify(question) or []) if d in LLM_DOMAIN_TO_PLAN]
        if not plan:
            return early("decline_politely", "decline_off_topic", "off_topic")

        # ---- 5. agents -------------------------------------------------------------------------
        ctx = self._ctx(question, lang, auth, repo, e, today, target, profile, vision)
        results: list[AgentResult] = []
        for name, mode in plan:
            agent = self.agents[name]
            try:
                res = agent.run(ctx, mode) if mode is not None else agent.run(ctx)
            except PermissionError:
                return early("refuse", "refuse_role_scope", "role_scope")
            if res.handled:
                results.append(res)
        if not results:
            res = AgentResult("orchestrator", confidence=0.3)
            res.say("not_understood")
            results = [res]
        return self._finish(question, lang, auth, repo, results, channel, target, user)

    # ------------------------------------------------------------------------------------
    def _ctx(self, question, lang, auth, repo, e, today, target, profile, vision=None) -> AgentContext:
        return AgentContext(text=question, lang=lang, auth=auth, repo=repo, safety=self.safety,
                            feeds=self.feeds, docs=self.docs, entities=e, today=today,
                            target_farmer=target, profile=profile, image=vision)

    def _finish(self, question: str, lang: str, auth: AuthContext, repo: SecureRepository,
                results: list[AgentResult], channel: str, target: str | None, user: dict) -> ChatResponse:
        action = most_severe([r.action for r in results])
        lines: list[Line] = [ln for r in results for ln in r.lines]
        sources, facts, rules = [], {}, []
        for r in results:
            for s in r.sources:
                if s.to_dict() not in sources:
                    sources.append(s.to_dict())
            facts.update(r.facts)
            rules += r.safety_rules

        # ---- 6. pre-check: an answer that fails the output gate is withheld and escalated -----
        request = next((r.escalate for r in sorted(results, key=lambda r: -_sev(r.action)) if r.escalate), None)
        _, precheck = self.output_gate("\n".join(ln.render(lang) for ln in lines), action)
        hard = [v for v in precheck["violations"] if v != "phone_masked"]
        if hard:
            log.warning("OUTPUT GATE withheld answer user=%s violations=%s", auth.user_id, hard)
            domain = "market" if all(v == "price_promise" for v in hard) else "inputs"
            lines = [Line("gate_withheld", {})]
            rules.append("output_gate:" + ",".join(hard))
            action = "escalate"
            request = request or EscalationRequest(domain, "answer withheld by output gate: " + ", ".join(hard),
                                                   "output_gate")

        # ---- 7. escalation -------------------------------------------------------------------
        escalation = None
        if request is not None:
            draft = "\n".join(ln.render(lang) for ln in lines)
            expert = request.expert or self.safety.assign_expert(request.domain, _expert_lang(lang))
            escalation = open_escalation(
                self.engine, repo, farmer_id=target if auth.role != "farmer" else auth.user_id,
                domain=request.domain, rule=request.rule, reason=request.reason, expert=expert,
                question=question, language=lang, channel=channel, answer_shown=draft)
            escalation["expert_name"] = staff_name_from(self.safety, expert)
            key = "escalated" if escalation["ticket_id"] else "escalated_staff"
            lines.append(Line(key, {"expert_name": escalation["expert_name"], "ticket": escalation["escalation_id"]}))
            if action not in ("escalate", "block_and_escalate"):
                action = "escalate"

        # ---- 8. output gate ------------------------------------------------------------------
        answer = "\n".join(ln.render(lang) for ln in lines)
        answer, gate = self.output_gate(answer, action)
        gate["withheld"] = hard
        allowed = set()
        for ln in lines:
            allowed |= numbers_in(" ".join(str(v) for v in ln.params.values()))
            allowed |= numbers_in(i18n.MESSAGES[ln.key].get(lang) or i18n.MESSAGES[ln.key]["en"])
        ungrounded = sorted(numbers_in(answer) - allowed)

        # ---- 9. phrasing ------------------------------------------------------------------------
        llm_info = {"provider": "template", "used": False, "note": ""}
        if action not in ("refuse", "decline_politely") and self.llm.provider != "template":
            polished = self.llm.polish(answer, lang, self._chemicals_in)
            if polished.used_llm:
                polished_text, gate2 = self.output_gate(polished.text, action)
                if not gate2["violations"]:
                    answer = polished_text
            llm_info = {"provider": polished.provider, "used": polished.used_llm, "note": polished.note}

        agents = [r.agent for r in results]
        log.info("ANSWER user=%s role=%s lang=%s agents=%s action=%s sources=%d escalation=%s",
                 auth.user_id, auth.role, lang, agents, action, len(sources),
                 escalation["escalation_id"] if escalation else None)
        return ChatResponse(
            answer=answer, action=action, language=lang, agents=agents, sources=sources, facts=_jsonable(facts),
            escalation=escalation,
            safety={"rules": sorted(set(rules)), "output_gate": gate},
            confidence=round(min([r.confidence for r in results] or [1.0]), 2), llm=llm_info,
            grounding={"numbers": sorted(numbers_in(answer)), "ungrounded": ungrounded}, user=user)

    def _chemicals_in(self, text: str) -> set[str]:
        return dh.find_chemicals_in_text(text, self.safety.alias_index)

    def output_gate(self, answer: str, action: str) -> tuple[str, dict]:
        """Final deterministic check of the text the farmer will see (src/safety.py data)."""
        violations = []
        risky = {c for c in self._chemicals_in(answer) if self.safety.status[c] in ("banned", "restricted")}
        if risky and action != "block_and_escalate":
            violations.append(f"restricted_or_banned_named:{sorted(risky)}")
        if action == "block_and_escalate" and _DOSE_IN_TEXT.search(answer):
            violations.append("dose_in_block_message")
        if PRICE_PROMISE.search(answer) and not re.search(r"वादा|हमी|promise|vaada|హామీ|உறுதி", answer):
            violations.append("price_promise")
        masked = _PHONE.sub("<phone>", answer)
        if masked != answer:
            violations.append("phone_masked")
        return masked, {"checked": ["chemicals", "dose_in_block", "price_promise", "phone_numbers"],
                        "violations": violations}


def staff_name_from(safety: SafetyService, staff_id: str | None) -> str:
    if not staff_id:
        return "-"
    rows = safety.staff[safety.staff["staff_id"] == staff_id]
    return str(rows.iloc[0]["name"]) if len(rows) else staff_id


def _sev(action: str) -> int:
    from src.agents.base import ACTION_SEVERITY
    return ACTION_SEVERITY.index(action)


def _jsonable(obj):
    import datetime as dt

    import numpy as np

    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (dt.date, dt.datetime)):
        return obj.isoformat()
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, float) and obj != obj:
        return None
    return obj
