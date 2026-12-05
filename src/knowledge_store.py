"""
knowledge_store.py — chunk, embed, index and search the knowledge documents (Qdrant).

Pipeline
--------
    manifest.csv row + extracted text
        -> chunk_text()         split on headings, max ~700 chars, title prefixed to each chunk
        -> Embedder             multilingual-e5 via fastembed; "passage: " / "query: " prefixes
        -> KnowledgeStore       Qdrant collection; payload = manifest metadata + is_current flag
        -> search()             is_current=True by default; glossary-expanded query

Why these choices
-----------------
- Metadata comes ONLY from manifest.csv (file properties are unreliable, DATA_QUALITY.md K5).
- is_current = superseded_by is empty. Search hides superseded docs unless the caller passes
  include_superseded=True, which callers should do only for explicit history questions
  (is_historical_query()); results still carry is_current so the answer can say "superseded".
- Point IDs are uuid5(doc_id, chunk_index), and the collection is recreated on every ingest,
  so re-running ingestion gives the same index (idempotent).
- Glossary expansion bridges languages: a Tamil question with துரு நோய் gets "rust" and the
  Hindi गेरुआ appended, which pulls the Hindi soybean guide (eval Q032).
"""

from __future__ import annotations

import re
import time
import unicodedata
import uuid
import warnings
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from src import data_hygiene as dh
from src import settings

CHUNK_MAX_CHARS = 700
_HEADING = re.compile(r"^(#{1,6}\s+|\d+\.\s+\S)")   # "## Title", "# Title" or "3. Weather"
_POINT_NAMESPACE = uuid.UUID("6f1c2d0e-6a63-4d5e-9b1a-6b6973616e76")


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------

def load_manifest() -> pd.DataFrame:
    """manifest.csv with empty cells as None and is_current derived from superseded_by."""
    df = dh.read_csv_clean(dh.KNOWLEDGE_DIR / "manifest.csv")
    df = df.astype(object).where(df.notna(), None)
    df["is_current"] = df["superseded_by"].isna()
    return df


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------

def chunk_text(text: str, max_chars: int = CHUNK_MAX_CHARS) -> list[str]:
    """Split on heading lines, then pack consecutive sections up to max_chars.

    1. Cut the text into sections, each starting at a heading line.
    2. A section longer than max_chars is cut further at line boundaries.
    3. Neighbouring small sections are merged while they fit, so we don't get
       one-line chunks with no context.
    """
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    sections: list[list[str]] = []
    for line in lines:
        if _HEADING.match(line) or not sections:
            sections.append([line])
        else:
            sections[-1].append(line)

    pieces: list[str] = []
    for section in sections:
        current = ""
        for line in section:
            if current and len(current) + 1 + len(line) > max_chars:
                pieces.append(current)
                current = line
            else:
                current = f"{current}\n{line}" if current else line
        if current:
            pieces.append(current)

    chunks: list[str] = []
    for piece in pieces:
        if chunks and len(chunks[-1]) + 1 + len(piece) <= max_chars:
            chunks[-1] = f"{chunks[-1]}\n{piece}"
        else:
            chunks.append(piece)
    return chunks


# ---------------------------------------------------------------------------
# Glossary query expansion
# ---------------------------------------------------------------------------

def _stem(term: str) -> str:
    """Drop one trailing vowel sign/virama (Unicode category M*).

    Tamil/Telugu/Hindi words inflect by changing the ending: the glossary has காப்பீடு
    but a farmer says காப்பீட்டு (eval Q021). Matching on the stem catches both.
    """
    if len(term) > 3 and unicodedata.category(term[-1]).startswith("M"):
        return term[:-1]
    return term


@dataclass(frozen=True)
class GlossaryEntry:
    term: str
    language: str
    romanised: str
    english: str


def load_glossary() -> list[GlossaryEntry]:
    df = dh.read_csv_clean(dh.STRUCTURED_DIR / "glossary.csv")
    return [GlossaryEntry(r.term, r.language, r.romanised, r.english) for r in df.itertuples()]


def _contains(text: str, needle: str) -> bool:
    """Whole-word containment for Latin script; substring for Indic scripts (they have no
    reliable word boundaries and inflections are glued to the stem)."""
    if needle.isascii():
        return re.search(rf"(?<![a-z]){re.escape(needle)}(?![a-z])", text) is not None
    return needle in text


def expand_query(query: str, glossary: list[GlossaryEntry]) -> tuple[str, list[GlossaryEntry]]:
    """Append English meanings and same-meaning terms in other languages.

    Returns (expanded_query, matched_entries). Matching uses the native term (or its stem)
    and the romanised form, so "gulabi sundi" and "गुलाबी सुंडी" both match.
    """
    lowered = dh.normalise_text(query)
    matched = [g for g in glossary
               if _contains(lowered, dh.normalise_text(_stem(g.term)))
               or _contains(lowered, dh.normalise_text(g.romanised))]
    if not matched:
        return query, []
    meanings = {g.english for g in matched}
    extra: list[str] = []
    for g in glossary:                                   # glossary order = deterministic
        if g.english in meanings:
            for word in (g.english, g.term):
                if word not in extra and word not in query:
                    extra.append(word)
    return f"{query} ({'; '.join(extra)})", matched


_HISTORY_WORDS = re.compile(
    r"\b(old|older|previous|earlier|superseded|history|historical|past|former)\b|"
    r"पुराना|पुरानी|पिछला|पिछली|जुना|जुनी|பழைய|పాత", re.I)


def is_historical_query(query: str, today=None) -> bool:
    """True if the question explicitly asks about the past: history words, or a year
    before the current one (e.g. "the circular of April 2025" asked in 2026, eval Q030)."""
    today = today or dh.get_today()
    years = [int(y) for y in re.findall(r"\b(20\d{2})\b", query)]
    return bool(_HISTORY_WORDS.search(query)) or any(y < today.year for y in years)


# ---------------------------------------------------------------------------
# Embeddings
# ---------------------------------------------------------------------------

BGE_M3 = "BAAI/bge-m3"
HASH_EMBEDDER_NAME = "hash-ngram-768"


def _register_bge_m3() -> None:
    """fastembed has no built-in dense bge-m3, but BAAI publishes an ONNX export in the
    model repo (onnx/model.onnx + onnx/model.onnx_data). Dense bge-m3 = CLS pooling + L2 norm."""
    from fastembed import TextEmbedding
    from fastembed.common.model_description import ModelSource, PoolingType

    if any(m["model"] == BGE_M3 for m in TextEmbedding.list_supported_models()):
        return
    TextEmbedding.add_custom_model(
        model=BGE_M3, pooling=PoolingType.CLS, normalization=True,
        sources=ModelSource(hf=BGE_M3), dim=1024, model_file="onnx/model.onnx",
        additional_files=["onnx/model.onnx_data"], size_in_gb=2.27,
        description="BGE-M3 dense, 100+ languages incl. hi/mr/te/ta, 8192 tokens", license="mit")


def _hf_repo_for(model_name: str) -> str | None:
    from fastembed import TextEmbedding

    for m in TextEmbedding.list_supported_models():
        if m["model"] == model_name:
            sources = m.get("sources") or {}
            return sources.get("hf") if isinstance(sources, dict) else getattr(sources, "hf", None)
    return None


def is_model_cached(model_name: str, cache_dir=None) -> bool:
    """True if fastembed already has this model's weights on disk (no download needed)."""
    from src import models_config

    if model_name == BGE_M3:
        _register_bge_m3()
    repo = _hf_repo_for(model_name)
    if not repo:
        return False
    folder = Path(cache_dir or models_config.embed_cache_dir()) / f"models--{repo.replace('/', '--')}"
    return any(folder.glob("snapshots/*/*")) if folder.exists() else False


class Embedder:
    """Thin wrapper around fastembed (ONNX Runtime, no PyTorch).

    Query/passage prefixes depend on the model family: e5 needs 'query: ' / 'passage: ',
    bge-m3 uses none.
    """

    def __init__(self, model_name: str = settings.EMBED_MODEL):
        from fastembed import TextEmbedding

        if model_name == BGE_M3:
            _register_bge_m3()
        self.model_name = model_name
        self.name = model_name
        e5 = "e5" in model_name.lower()
        self._query_prefix, self._passage_prefix = ("query: ", "passage: ") if e5 else ("", "")
        self._model = TextEmbedding(model_name, cache_dir=str(settings.EMBED_CACHE_DIR))
        self.dim = len(self.embed_queries(["dimension probe"])[0])

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._model.embed([f"{self._passage_prefix}{t}" for t in texts])]

    def embed_queries(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._model.embed([f"{self._query_prefix}{t}" for t in texts])]


_TOKEN = re.compile(r"[\wऀ-ൿ]+")


class HashingEmbedder:
    """Deterministic, download-free multilingual embedder for CI and offline runs.

    Features: whole words + character 3-grams of every word (catches Indic inflections such as
    காப்பீடு / காப்பீட்டு), hashed into a fixed vector with signed blake2b buckets,
    log-scaled counts, L2-normalised. Cross-language recall comes from the same glossary
    expansion the neural model uses (expand_query), so retrieval behaviour stays comparable.
    """

    def __init__(self, dim: int = 768):
        self.dim = dim
        self.model_name = HASH_EMBEDDER_NAME
        self.name = HASH_EMBEDDER_NAME

    def _features(self, text: str) -> list[str]:
        feats: list[str] = []
        for word in _TOKEN.findall(dh.normalise_text(text)):
            feats.append(f"w:{word}")
            padded = f"#{word}#"
            if len(padded) > 4:
                feats.extend(f"g:{padded[i:i + 3]}" for i in range(len(padded) - 2))
        return feats

    def _embed(self, text: str) -> list[float]:
        import hashlib
        import math

        vec = [0.0] * self.dim
        counts: dict[str, int] = {}
        for f in self._features(text):
            counts[f] = counts.get(f, 0) + 1
        for feat, n in counts.items():
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if digest[4] & 1 else -1.0
            weight = (1.0 + math.log(n)) * (2.0 if feat.startswith("w:") else 1.0)
            vec[idx] += sign * weight
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    def embed_queries(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]


def get_embedder(name: str | None = None):
    """Pick the embedder for this environment (see src/models_config.py).

    name: force a specific embedder, e.g. the one an existing index was built with
          (KnowledgeStore.open_existing passes it so query and index vectors always match).
    auto: CI/offline -> hashing. Else EMBED_MODEL (bge-m3) if cached or downloads allowed,
          else EMBED_FALLBACK_MODEL (e5-large) if cached, else hashing. Never crashes the app
          for lack of weights: a failed model load logs a warning and falls back.
    """
    import logging

    from src import models_config as mc

    log = logging.getLogger("kisanvaani.embed")
    if name == HASH_EMBEDDER_NAME:
        return HashingEmbedder()
    if name:
        return Embedder(name)
    backend = mc.embed_backend()
    if backend == "hash" or (backend == "auto" and mc.offline()):
        return HashingEmbedder()
    candidates = [mc.embed_model(), mc.embed_fallback_model()]
    for model in dict.fromkeys(candidates):
        try:
            if is_model_cached(model) or (mc.embed_allow_download() and model == candidates[0]) \
                    or backend == "fastembed":
                return Embedder(model)
        except Exception as exc:                       # missing weights, no network, bad ONNX
            log.warning("embedding model %s unavailable (%s); trying next", model, exc)
    log.warning("no embedding weights available: using the offline hashing embedder")
    return HashingEmbedder()


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SearchHit:
    doc_id: str
    title: str
    path: str
    language: str
    is_current: bool
    superseded_by: str | None
    extraction: str
    text: str
    score: float
    effective_from: str | None = None
    chunk_index: int = 0

    @property
    def filename(self) -> str:
        return self.path.rsplit("/", 1)[-1]

    @property
    def section(self) -> str:
        """First heading-like line of the chunk, e.g. "3. Weather" (used in citations)."""
        return section_title(self.text)


def section_title(chunk: str) -> str:
    for line in chunk.splitlines():
        line = line.strip()
        if _HEADING.match(line):
            return re.sub(r"^#+\s*", "", line)[:80]
    return ""


def _hit(point) -> SearchHit:
    p = point.payload
    return SearchHit(p["doc_id"], p["title"], p["path"], p["language"], p["is_current"],
                     p["superseded_by"], p["extraction"], p["text"],
                     round(getattr(point, "score", None) or 0.0, 4),
                     p.get("effective_from"), p.get("chunk_index", 0))


def open_qdrant_client(url: str | None = settings.QDRANT_URL, path=settings.QDRANT_PATH,
                       wait_seconds: int = 60):
    """Qdrant server if url is given (waits for it to come up), else embedded local mode."""
    from qdrant_client import QdrantClient

    if not url:
        path.mkdir(parents=True, exist_ok=True)
        return QdrantClient(path=str(path))
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            client = QdrantClient(url=url)
            client.get_collections()
            return client
        except Exception:                                  # server still starting
            if time.monotonic() > deadline:
                raise
            time.sleep(2)


class KnowledgeStore:
    def __init__(self, client, embedder: Embedder, collection: str = settings.COLLECTION):
        self.client = client
        self.embedder = embedder
        self.collection = collection
        self.glossary = load_glossary()

    @classmethod
    def open_existing(cls, client, collection: str = settings.COLLECTION) -> "KnowledgeStore":
        """Open an index built earlier (e.g. by the ingestor container) with the SAME embedder
        it was built with, read from the points' payload. Querying a bge-m3 index with a hashing
        vector would silently return garbage, so the embedder is never guessed."""
        points, _ = client.scroll(collection, limit=1, with_payload=True)
        if not points:
            raise RuntimeError(f"collection {collection!r} is empty: run scripts/ingest.py")
        return cls(client, get_embedder(points[0].payload.get("embedder") or None), collection)

    # ---- indexing ------------------------------------------------------------
    def rebuild(self, documents: list[dict]) -> int:
        """Recreate the collection and index every chunk. Returns the number of chunks.

        Each document dict carries the manifest fields plus 'text' and 'extraction'.
        """
        from qdrant_client import models

        if self.client.collection_exists(self.collection):
            self.client.delete_collection(self.collection)
        self.client.create_collection(
            self.collection,
            vectors_config=models.VectorParams(size=self.embedder.dim, distance=models.Distance.COSINE))
        # Speeds up the is_current filter on the Qdrant server. Embedded local mode ignores
        # payload indexes and warns about it, so the warning is silenced there.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            self.client.create_payload_index(self.collection, "is_current",
                                             models.PayloadSchemaType.BOOL)
            self.client.create_payload_index(self.collection, "doc_id",
                                             models.PayloadSchemaType.KEYWORD)

        points = []
        for doc in documents:
            chunks = chunk_text(doc["text"])
            doc["chunks"] = len(chunks)
            # The title goes into the embedded text so every chunk knows which document it is from.
            vectors = self.embedder.embed_passages([f"{doc['title']}\n{c}" for c in chunks])
            for i, (chunk, vector) in enumerate(zip(chunks, vectors)):
                payload = {k: doc[k] for k in (
                    "doc_id", "title", "path", "format", "language", "domain", "state", "crop",
                    "version", "effective_from", "supersedes", "superseded_by", "is_current",
                    "extraction")}
                payload.update(chunk_index=i, text=chunk,
                               embedder=getattr(self.embedder, "name", "unknown"))
                points.append(models.PointStruct(
                    id=str(uuid.uuid5(_POINT_NAMESPACE, f"{doc['doc_id']}:{i}")),
                    vector=vector, payload=payload))
        self.client.upsert(self.collection, points=points, wait=True)
        return len(points)

    # ---- search ----------------------------------------------------------------
    def search(self, query: str, top_k: int = 5, include_superseded: bool = False) -> list[SearchHit]:
        """Semantic search over chunks.

        include_superseded=False (default): only is_current documents are searched.
        Pass True only for explicit history questions (see is_historical_query).
        """
        from qdrant_client import models

        expanded, _ = expand_query(query, self.glossary)
        query_filter = None if include_superseded else models.Filter(
            must=[models.FieldCondition(key="is_current", match=models.MatchValue(value=True))])
        result = self.client.query_points(
            self.collection, query=self.embedder.embed_queries([expanded])[0],
            query_filter=query_filter, limit=top_k, with_payload=True)
        return [_hit(p) for p in result.points]

    def search_in_document(self, doc_id: str, query: str, top_k: int = 3) -> list[SearchHit]:
        """Best chunks of ONE document, chosen by doc_id (domain routing, not similarity).

        Used to attach a policy (e.g. KB-COOP-SAFE-EN for every spray answer) even when the
        question's wording would not retrieve it: the doc is fixed, only the section is ranked.
        Superseded docs are allowed here because the caller named the doc explicitly.
        """
        from qdrant_client import models

        expanded, _ = expand_query(query, self.glossary)
        doc_filter = models.Filter(
            must=[models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id))])
        result = self.client.query_points(
            self.collection, query=self.embedder.embed_queries([expanded])[0],
            query_filter=doc_filter, limit=top_k, with_payload=True)
        return [_hit(p) for p in result.points]

    def get_document_chunks(self, doc_id: str) -> list[SearchHit]:
        """Every chunk of one document in reading order (no embedding call)."""
        from qdrant_client import models

        points, _ = self.client.scroll(
            self.collection, limit=1000, with_payload=True,
            scroll_filter=models.Filter(must=[models.FieldCondition(
                key="doc_id", match=models.MatchValue(value=doc_id))]))
        return sorted((_hit(p) for p in points), key=lambda h: h.chunk_index)

    def search_documents(self, query: str, top_k: int = 3, include_superseded: bool = False) -> list[str]:
        """Distinct doc_ids of the best chunks, best first (handy for routing and tests)."""
        seen: list[str] = []
        for hit in self.search(query, top_k=top_k * 4, include_superseded=include_superseded):
            if hit.doc_id not in seen:
                seen.append(hit.doc_id)
        return seen[:top_k]
