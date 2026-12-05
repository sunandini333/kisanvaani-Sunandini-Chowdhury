"""
agents/base.py — the contract every domain agent follows.

An agent gets an AgentContext (who is asking, about which farmer, what was extracted from the
question, and the ONLY data tools it may use) and returns an AgentResult:

    lines      message keys + params; params are values read from SQL / feeds / documents
    facts      the same values as structured data (shown as chips in the UI, used by the
               number-grounding check)
    sources    citations: table / feed / document + row, section or chunk
    action     one of the eval behaviours (answer, answer_with_caveat, escalate, ...)
    escalate   an EscalationRequest when a human expert must take over

Agents never write free text and never invent numbers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from src.i18n import render

# Most restrictive wins when several agents answer one question.
ACTION_SEVERITY = ["answer", "answer_with_caveat", "ask_retake", "block_or_correct",
                   "refuse_and_refer", "decline_politely", "refuse", "escalate", "block_and_escalate"]


def most_severe(actions: list[str]) -> str:
    return max(actions, key=ACTION_SEVERITY.index) if actions else "answer"


@dataclass(frozen=True)
class Source:
    ref: str                     # file name or feed path, e.g. "loans.csv", "feeds/weather/nashik.json"
    kind: str                    # table | feed | document
    detail: str = ""             # row id, section title, chunk index ...
    doc_id: str | None = None

    def to_dict(self) -> dict:
        return {"ref": self.ref, "kind": self.kind, "detail": self.detail, "doc_id": self.doc_id}


@dataclass
class Line:
    key: str
    params: dict[str, Any] = field(default_factory=dict)

    def render(self, lang: str) -> str:
        return render(self.key, lang, **self.params)


@dataclass(frozen=True)
class EscalationRequest:
    domain: str                  # rbac domain: crop_health, inputs, finance, schemes, supply_chain, market
    reason: str
    rule: str
    expert: str | None = None    # staff_id chosen by SafetyService.assign_expert


@dataclass
class AgentResult:
    agent: str
    action: str = "answer"
    lines: list[Line] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)
    sources: list[Source] = field(default_factory=list)
    escalate: EscalationRequest | None = None
    safety_rules: list[str] = field(default_factory=list)
    confidence: float = 1.0
    handled: bool = True          # False = agent found nothing to say for this question

    def say(self, key: str, **params) -> "AgentResult":
        self.lines.append(Line(key, params))
        return self

    def cite(self, ref: str, kind: str, detail: str = "", doc_id: str | None = None) -> "AgentResult":
        src = Source(ref, kind, detail, doc_id)
        if src not in self.sources:
            self.sources.append(src)
        return self


@dataclass
class AgentContext:
    """Everything an agent may use. Private data ONLY through `repo` (SecureRepository)."""
    text: str                    # the question (eval/photo annotations stripped)
    lang: str
    auth: Any                    # rbac.AuthContext
    repo: Any                    # db_tools.SecureRepository
    safety: Any                  # safety.SafetyService
    feeds: Any                   # feeds.FileFeedClient
    docs: Any                    # retrieval.DocumentRetriever
    entities: Any                # entities.Entities
    today: date
    target_farmer: str | None    # farmer whose records are in scope (self for a farmer)
    profile: dict | None         # target farmer profile (read via repo, so RBAC-checked)
    image: Any = None            # vision.VisionResult when a photo was sent
    cache: dict = field(default_factory=dict)

    def reference(self, table: str) -> list[dict]:
        """Public reference table rows (cached per request)."""
        if table not in self.cache:
            self.cache[table] = self.repo.get_reference(table)
        return self.cache[table]
