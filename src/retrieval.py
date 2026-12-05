"""
retrieval.py — how agents read documents: semantic search + exact section quotes, with citations.

Two backends behind one interface:
    LocalBackend   a KnowledgeStore (embedded Qdrant or Qdrant server) in this process
    HttpBackend    the rag-service over HTTP (gateway container in docker-compose)

DocumentRetriever adds what agents need on top of search:
    full_text(doc_id)            the document's chunks re-joined in reading order
    section_window(doc_id, rx)   the section that contains a regex anchor (e.g. "Pink bollworm")
    action_lines(...)            the "what to do" lines of that section (install / drain / spray)
    find_line(doc_id, rx)        one exact line + its section, for policy citations

Why exact lines and not generated summaries: a quoted line can be checked by anyone against the
source document, and every number in it (e.g. "8 adults per leaf") is grounded by construction.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.knowledge_store import SearchHit, load_manifest

# Section headings: "## 2. Whitefly", "# Title", "3. Weather" (same line), never "1." alone.
_HEADING_LINE = re.compile(r"^(#{1,6}[ \t]+\S.*|\d+\.[ \t]+\S.*)$", re.M)
_LIST_MARKER = re.compile(r"^\s*(\d+\.|•|-|\*)\s*$")
_SENTENCE_END = re.compile(r"[.:!?।”\")]\s*$")

# The two Devanagari PDFs lose their heading layout in extraction ("3. " + title on later
# lines, words glued together), so their section anchors are listed explicitly.
SECTION_ANCHORS: dict[str, list[tuple[str, str]]] = {
    "KB-CROP-SOY-HI": [
        (r"1\.\s*बुवाई", "1. बुवाई (Sowing)"),
        (r"\(Yellow Mosaic\)", "2. पीला मोज़ेक रोग (Yellow Mosaic)"),
        (r"\(Rust\)", "3. गेरुआ रोग (Rust)"),
        (r"\(Girdle Beetle\)", "4. चक्र भृंग और तना मक्खी (Girdle Beetle / Stem Fly)"),
        (r"ड़काव\s*के\s*नियम|ड़कावकेनियम", "5. छिड़काव के नियम (Spraying rules)"),
        (r"कटाई\s*और\s*भंडारण|कटाईऔरभंडारण", "6. कटाई और भंडारण (Harvest and storage)"),
    ],
    "KB-CROP-ONI-MR": [
        (r"1\.\s*काढणी", "1. काढणी (Harvest)"),
        (r"चाळीत\s*साठवण|चाळीतसाठवण", "2. चाळीत साठवण (Storage in shed)"),
        (r"शीतगृहात\s*साठवण|शीतगृहातसाठवण", "3. शीतगृहात साठवण (Cold storage)"),
        (r"विकायचे\s*की\s*साठवायचे|विकायचेकीसाठवायचे", "4. आता विकायचे की साठवायचे? (Sell or store)"),
        (r"फुलकिडे\s*आणि|फुलकिडेआणि", "5. फुलकिडे आणि करपा (Thrips and blotch)"),
    ],
}

ACTION_WORDS = re.compile(
    r"\binstall|\bspray|\bdrain|\bremove|\bdestroy|\btraps?\b|\bavoid|\balleys|\bgraze|\bshred|"
    r"\bsplit\b|छिड़काव|ट्रैप|उखाड़|नष्ट|फवारणी|तोड़कर", re.I)


@dataclass(frozen=True)
class Section:
    title: str
    start: int
    end: int


class LocalBackend:
    def __init__(self, store):
        self.store = store

    def search(self, query: str, top_k: int = 5, include_superseded: bool = False) -> list[SearchHit]:
        return self.store.search(query, top_k=top_k, include_superseded=include_superseded)

    def search_in_document(self, doc_id: str, query: str, top_k: int = 3) -> list[SearchHit]:
        return self.store.search_in_document(doc_id, query, top_k=top_k)

    def get_document_chunks(self, doc_id: str) -> list[SearchHit]:
        return self.store.get_document_chunks(doc_id)


def _hit_from_json(d: dict) -> SearchHit:
    return SearchHit(d["doc_id"], d["title"], d["path"], d["language"], d["is_current"],
                     d.get("superseded_by"), d["extraction"], d["text"], d.get("score", 0.0),
                     d.get("effective_from"), d.get("chunk_index", 0))


class HttpBackend:
    """Client for services/rag_service (same three calls over HTTP)."""

    def __init__(self, base_url: str, client=None, timeout: float = 30.0):
        import httpx

        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.Client(timeout=timeout)

    def _post(self, path: str, payload: dict) -> list[SearchHit]:
        r = self.client.post(f"{self.base_url}{path}", json=payload)
        r.raise_for_status()
        return [_hit_from_json(h) for h in r.json()["hits"]]

    def search(self, query: str, top_k: int = 5, include_superseded: bool = False) -> list[SearchHit]:
        return self._post("/search", {"query": query, "top_k": top_k,
                                      "include_superseded": include_superseded})

    def search_in_document(self, doc_id: str, query: str, top_k: int = 3) -> list[SearchHit]:
        return self._post("/search_in_document", {"doc_id": doc_id, "query": query, "top_k": top_k})

    def get_document_chunks(self, doc_id: str) -> list[SearchHit]:
        r = self.client.get(f"{self.base_url}/documents/{doc_id}/chunks")
        r.raise_for_status()
        return [_hit_from_json(h) for h in r.json()["hits"]]


class DocumentRetriever:
    def __init__(self, backend):
        self.backend = backend
        self._text: dict[str, str] = {}
        manifest = load_manifest()
        self.manifest = {r["doc_id"]: r for r in manifest.to_dict(orient="records")}

    # ---- metadata ---------------------------------------------------------------
    def filename(self, doc_id: str) -> str:
        return self.manifest[doc_id]["path"].rsplit("/", 1)[-1]

    def meta(self, doc_id: str) -> dict:
        return self.manifest[doc_id]

    # ---- search -----------------------------------------------------------------------
    def search(self, query: str, top_k: int = 5, include_superseded: bool = False) -> list[SearchHit]:
        return self.backend.search(query, top_k=top_k, include_superseded=include_superseded)

    def search_in_document(self, doc_id: str, query: str, top_k: int = 3) -> list[SearchHit]:
        return self.backend.search_in_document(doc_id, query, top_k=top_k)

    # ---- document text and sections ------------------------------------------------------
    def full_text(self, doc_id: str) -> str:
        if doc_id not in self._text:
            chunks = self.backend.get_document_chunks(doc_id)
            self._text[doc_id] = "\n".join(c.text for c in chunks)
        return self._text[doc_id]

    def sections(self, doc_id: str) -> list[Section]:
        text = self.full_text(doc_id)
        starts: list[tuple[int, str]] = []
        if doc_id in SECTION_ANCHORS:
            for rx, title in SECTION_ANCHORS[doc_id]:
                m = re.search(rx, text)
                if m:
                    starts.append((m.start(), title))
        else:
            for m in _HEADING_LINE.finditer(text):
                starts.append((m.start(), re.sub(r"^#+\s*", "", m.group(0)).strip()[:80]))
        starts.sort()
        return [Section(title, pos, starts[i + 1][0] if i + 1 < len(starts) else len(text))
                for i, (pos, title) in enumerate(starts)]

    def section_at(self, doc_id: str, pos: int) -> str:
        title = ""
        for s in self.sections(doc_id):
            if s.start <= pos:
                title = s.title
        return title

    def section_window(self, doc_id: str, anchor: str) -> tuple[str, str] | None:
        """(section text from the anchor to the next section, section title) or None."""
        text = self.full_text(doc_id)
        m = re.search(anchor, text, re.I)
        if not m:
            return None
        end = next((s.start for s in self.sections(doc_id) if s.start > m.start()), len(text))
        return text[m.start():end], self.section_at(doc_id, m.start())

    @staticmethod
    def reflow(block: str) -> list[str]:
        """Re-join PDF-wrapped lines into sentences; drop bare list markers ('1.', '•')."""
        out: list[str] = []
        for raw in block.splitlines():
            line = raw.strip()
            if not line or _LIST_MARKER.match(line):
                if out and not out[-1].endswith("\n"):
                    out[-1] += "\n"
                continue
            if out and not out[-1].endswith("\n") and not _SENTENCE_END.search(out[-1]) \
                    and not _HEADING_LINE.match(line):
                out[-1] = f"{out[-1]} {line}"
            else:
                out.append(line)
        return [re.sub(r"\s+", " ", o).strip() for o in out if o.strip()]

    def action_lines(self, doc_id: str, anchor: str, max_lines: int = 3,
                     max_chars: int = 260) -> tuple[list[str], str] | None:
        window = self.section_window(doc_id, anchor)
        if not window:
            return None
        block, title = window
        lines = [ln for ln in self.reflow(block) if ACTION_WORDS.search(ln)]
        return [ln[:max_chars] for ln in lines[:max_lines]], title

    def find_line(self, doc_id: str, pattern: str) -> tuple[str, str] | None:
        """First reflowed line matching `pattern`, with its section title."""
        text = self.full_text(doc_id)
        for line in self.reflow(text):
            if re.search(pattern, line, re.I):
                pos = text.find(line[:25])
                return line, self.section_at(doc_id, max(pos, 0))
        return None
