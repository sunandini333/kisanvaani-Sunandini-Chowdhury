"""
llm.py — optional LLM layer: Gemini 2.5 Flash or Groq Llama-3.3-70B, via structured tool calls.

The LLM is NEVER the source of a fact. It has two narrow jobs, both behind a deterministic check:

  classify(question)  -> route_query(domains=[...]) tool call. Used only when the keyword router
                         found no domain, to rescue paraphrases before declining as off-topic.
  polish(draft, lang) -> final_answer(answer=...) tool call. Rewrites the template answer into
                         natural language. The rewrite is accepted only if it contains exactly
                         the same numbers and the same IDs as the draft, adds no price promise,
                         and names no chemical the draft did not name. Otherwise the template
                         answer is used (and the reason is recorded in the response).

provider == "template" (no key, CI=true, or LLM_PROVIDER=template): no network call at all; the
deterministic template answer is returned unchanged.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

from src import models_config as mc

log = logging.getLogger("kisanvaani.llm")

DOMAINS = ["crop_health", "inputs_spraying", "weather", "market", "supply_chain", "finance", "schemes",
           "off_topic"]
LANGUAGE_NAMES = {"en": "English", "hi": "Hindi (Devanagari)", "hi-en": "Hinglish (Hindi in Latin script)",
                  "mr": "Marathi", "te": "Telugu", "ta": "Tamil"}

ROUTE_TOOL = {
    "name": "route_query",
    "description": "Pick the agricultural assistant domains needed to answer the farmer's question.",
    "parameters": {"type": "object", "properties": {
        "domains": {"type": "array", "items": {"type": "string", "enum": DOMAINS},
                    "description": "One or more domains; off_topic if not about farming."}},
        "required": ["domains"]},
}
ANSWER_TOOL = {
    "name": "final_answer",
    "description": "Return the rewritten answer for the farmer.",
    "parameters": {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]},
}

_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w])")
_ID = re.compile(r"\b(?:[A-Z]{1,3}\d{3,}|TK-[0-9a-f]{6,}|ESC-[0-9a-f]{6,}|\d{4}/DRIP/\d+)\b")
_PROMISE = re.compile(r"guarantee|definitely|for sure|will (surely )?(rise|increase|go up)|पक्का|नक्की|ज़रूर बढ़",
                      re.I)


def numbers_in(text: str) -> set[str]:
    out = set()
    for m in _NUMBER.findall(text or ""):
        v = m.replace(",", "")
        try:
            f = float(v)
            out.add(str(int(f)) if f == int(f) else str(f))
        except ValueError:
            continue
    return out


def ids_in(text: str) -> set[str]:
    return set(_ID.findall(text or ""))


@dataclass(frozen=True)
class Polished:
    text: str
    provider: str
    used_llm: bool
    note: str = ""


def check_rewrite(draft: str, rewrite: str, chemicals_in=None) -> str | None:
    """None if the rewrite is safe to show, else the reason it was rejected."""
    if not rewrite or not rewrite.strip():
        return "empty"
    if numbers_in(draft) != numbers_in(rewrite):
        return f"numbers changed: draft {sorted(numbers_in(draft))} vs {sorted(numbers_in(rewrite))}"
    if not ids_in(draft) <= ids_in(rewrite):
        return "ids dropped"
    if _PROMISE.search(rewrite) and not _PROMISE.search(draft):
        return "price promise added"
    if chemicals_in is not None and not chemicals_in(rewrite) <= chemicals_in(draft):
        return "new chemical named"
    return None


class LLMRouter:
    def __init__(self, provider: str | None = None, client=None):
        self.provider = provider or mc.llm_provider()
        self._client = client

    @property
    def client(self):
        if self._client is None:
            import httpx

            self._client = httpx.Client(timeout=mc.http_timeout())
        return self._client

    @property
    def model(self) -> str:
        return {"gemini": mc.gemini_model(), "groq": mc.groq_model()}.get(self.provider, "template")

    # ---- provider calls -------------------------------------------------------------------
    def _call_tool(self, tool: dict, system: str, user: str) -> dict:
        if self.provider == "gemini":
            url = f"{mc.gemini_base_url()}/v1beta/models/{mc.gemini_model()}:generateContent"
            body = {"systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": user}]}],
                    "tools": [{"functionDeclarations": [tool]}],
                    "toolConfig": {"functionCallingConfig": {"mode": "ANY",
                                                             "allowedFunctionNames": [tool["name"]]}},
                    "generationConfig": {"temperature": 0}}
            r = self.client.post(url, params={"key": mc.gemini_api_key()}, json=body)
            r.raise_for_status()
            for part in r.json()["candidates"][0]["content"]["parts"]:
                if "functionCall" in part:
                    return part["functionCall"].get("args") or {}
            raise ValueError("no functionCall in Gemini response")
        if self.provider == "groq":
            body = {"model": mc.groq_model(), "temperature": 0,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    "tools": [{"type": "function", "function": tool}],
                    "tool_choice": {"type": "function", "function": {"name": tool["name"]}}}
            r = self.client.post(f"{mc.groq_base_url()}/chat/completions",
                                 headers={"Authorization": f"Bearer {mc.groq_api_key()}"}, json=body)
            r.raise_for_status()
            call = r.json()["choices"][0]["message"]["tool_calls"][0]["function"]
            return json.loads(call["arguments"])
        raise RuntimeError("template provider makes no calls")

    # ---- public API -------------------------------------------------------------------------
    def classify(self, question: str) -> list[str] | None:
        if self.provider == "template":
            return None
        try:
            args = self._call_tool(
                ROUTE_TOOL,
                "You route questions for a farmers' cooperative assistant in India. Choose domains only; "
                "never answer the question.",
                question)
            domains = [d for d in args.get("domains", []) if d in DOMAINS]
            return domains or None
        except Exception as exc:
            log.warning("LLM classify failed (%s)", type(exc).__name__)
            return None

    def polish(self, draft: str, language: str, chemicals_in=None) -> Polished:
        if self.provider == "template":
            return Polished(draft, "template", False)
        system = (
            f"You rewrite answers for small farmers in {LANGUAGE_NAMES.get(language, 'English')}. "
            "Make the text short, warm and simple. Keep EVERY number, date, ID, product name and "
            "English term in brackets exactly as written. Do not add any fact, number, advice, dose or "
            "promise. Do not remove any fact. Return the result with the final_answer tool.")
        try:
            args = self._call_tool(ANSWER_TOOL, system, draft)
            rewrite = str(args.get("answer", "")).strip()
        except Exception as exc:
            log.warning("LLM polish failed (%s); using template", type(exc).__name__)
            return Polished(draft, "template", False, f"llm_error:{type(exc).__name__}")
        problem = check_rewrite(draft, rewrite, chemicals_in)
        if problem:
            log.warning("LLM rewrite rejected: %s", problem)
            return Polished(draft, "template", False, f"rejected: {problem}")
        return Polished(rewrite, f"{self.provider}:{self.model}", True)
