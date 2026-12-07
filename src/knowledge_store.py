"""
knowledge_store.py — chunk, embed, index and search the knowledge documents (Qdrant).

Pipeline
--------
    manifest.csv row + extracted text
        -> chunk_text()         split on headings, max ~700 chars, title prefixed to each chunk
        -> Embedder             dense: bge-m3 / multilingual-e5 via fastembed (hashing in CI)
        -> sparse encoder       token-hash BM25 (or a fastembed sparse model), IDF by Qdrant
        -> KnowledgeStore       Qdrant collection, named vectors "dense" + "sparse";
                                payload = manifest metadata + is_current + encoder names
        -> search()             glossary + intent-cue expansion, is_current filter,
                                dense & sparse prefetch (top 20 each) -> RRF fusion
                                -> optional bge-reranker-v2-m3 cross-encoder -> top_k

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
    category: str = ""


def load_glossary() -> list[GlossaryEntry]:
    df = dh.read_csv_clean(dh.STRUCTURED_DIR / "glossary.csv")
    return [GlossaryEntry(r.term, r.language, r.romanised, r.english, getattr(r, "category", "") or "")
            for r in df.itertuples()]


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


# ---------------------------------------------------------------------------
# Intent cues: regional wording -> canonical English policy vocabulary
# ---------------------------------------------------------------------------
# Why: the cooperative POLICIES are English, while farmers name a crop in their own language.
# In the Phase 2/3 baseline the crop word won: "उद्या कांद्यावर फवारणी करू का?" retrieved the
# Marathi onion guide instead of the spray-safety policy (eval Q041; also Q014, Q046, Q048,
# Q069, Q075). A cue recognises the INTENT (spraying, cold storage, tank mix, money debited,
# order, fertiliser) in any of the six languages and appends the policy's own vocabulary, so
# both the dense and the sparse channel can reach the right document. Terms are matched like
# glossary terms (whole word for Latin script, stem substring for Indic scripts).

@dataclass(frozen=True)
class QueryCue:
    name: str
    terms: tuple[str, ...]
    expansion: str
    skip_if_problem: bool = False     # a pest/disease question wants the crop guide, not the policy
    min_chemicals: int = 0            # also fire when >= this many distinct chemicals are named
    skip_terms: tuple[str, ...] = ()  # words that mean a different intent (see cold_storage)


QUERY_CUES: tuple[QueryCue, ...] = (
    QueryCue("spray_safety", (
        "spray", "spraying", "chhidkav", "chidkav", "dawa daal", "dawai daal",
        "छिड़काव", "छिड़क", "स्प्रे", "दवा डाल",                       # hi
        "फवारणी", "फवार", "औषध मार",                                  # mr
        "పిచికారీ", "మందు కొట్ట", "స్ప్రే",                             # te
        "தெளி", "மருந்து அடி", "ஸ்ப்ரே"),                                # ta
        "pesticide spray safety policy: weather, rain within 6 hours, wind speed, when not to spray",
        skip_if_problem=True),
    QueryCue("tank_mix", (
        "mix", "mixing", "mixed", "tank", "tanki", "milakar", "milake",
        "मिलाकर", "मिला कर", "मिश्रण", "टंकी", "मिसळ", "एकत्र", "కలిపి", "கலந்து"),
        "tank mix of two pesticide products in one tank, no dose for mixing, crop protection safety policy",
        min_chemicals=2),
    QueryCue("cold_storage", (
        "cold storage", "cold store", "कोल्ड स्टोरेज", "शीतगृह", "शीत गृह",
        "కోల్డ్ స్టోరేజ్", "శీతల గిడ్డంగి", "குளிர்பதன", "குளிர் பதன", "கோல்ட் ஸ்டோரேஜ்"),
        "cold storage booking policy: free space available, minimum quintals, rent per quintal per month",
        # "how much weight does onion lose in cold storage" / "sell now or store?" are storage
        # PRACTICE questions answered by the crop guide, not by the booking policy.
        skip_terms=("weight", "loss", "shrink", "rot", "sprout", "sell", "bechu", "bechna",
                    "वजन", "घट", "सड़", "अंकुर", "नुकसान", "बेच", "वजनात", "कुज", "विकू", "विक",
                    "బరువు", "అమ్మ", "எடை", "அழுகு", "விற்")),
    QueryCue("money_debit", (
        "debit", "debited", "deducted", "deduction", "paise kat", "paisa kat", "kat gaye", "kat gaya",
        "पैसे कट", "पैसा कट", "कट गए", "कट गया", "खाते से", "डेबिट", "कटौती", "पैसे कापले", "कपात"),
        "member credit: amount debited to the member account for an input order, adjusted against produce payment"),
    QueryCue("input_order", (
        "order", "delivery", "delivered", "nahi aaya", "aaya nahi",
        "ऑर्डर", "डिलीवरी", "नहीं आया", "मंगवा", "मागणी", "ఆర్డర్", "ஆர்டர்"),
        "input ordering and delivery policy: order status, delivery time from the depot"),
    QueryCue("fertiliser", (
        "fertiliser", "fertilizer", "urea", "dap", "khaad", "khad",
        "खाद", "यूरिया", "डीएपी", "खत", "ఎరువు", "యూరియా", "உரம்", "யூரியா"),
        "fertiliser urea DAP: input order from the cooperative depot, stock limit per acre"),
    QueryCue("credit_loan", (
        "loan", "instalment", "installment", "emi", "moneylender", "kcc", "karz", "karza", "kist",
        "kisht", "sahukar", "कर्ज", "कर्ज़", "किस्त", "साहूकार", "लोन", "ब्याज", "सावकार",
        "రుణం", "అప్పు", "வட்டி", "கடன்"),
        "Kisan Credit Card KCC crop loan: instalment repayment, interest rate, avoid moneylender borrowing"),
)

# Words that make a question a crop PROBLEM (so a spray word means "what to spray for it").
_PROBLEM_WORDS = ("pest", "disease", "insect", "keeda", "keede", "rog", "bimari", "sundi", "ali",
                  "रोग", "बीमारी", "कीड़ा", "कीड़े", "कीट", "इल्ली", "अळी", "किडी", "पुरुगु",
                  "పురుగు", "తెగులు", "దోమ", "பூச்சி", "நோய்", "புழு")


def _matches(lowered: str, term: str) -> bool:
    return _contains(lowered, dh.normalise_text(_stem(term)))


def detect_cues(query: str, glossary: list[GlossaryEntry], alias_index: dict | None = None) -> list[QueryCue]:
    """The intent cues present in a question (deterministic order = QUERY_CUES order)."""
    lowered = dh.normalise_text(query)
    problem = any(_matches(lowered, w) for w in _PROBLEM_WORDS) or any(
        g.category in ("pest", "disease") and (
            _matches(lowered, g.term) or _contains(lowered, dh.normalise_text(g.romanised))
            or _contains(lowered, dh.normalise_text(g.english.split(" (")[0])))
        for g in glossary)
    n_chemicals = len(dh.find_chemicals_in_text(query, alias_index)) if alias_index else 0
    fired = []
    for cue in QUERY_CUES:
        if (cue.skip_if_problem and problem) or any(_matches(lowered, t) for t in cue.skip_terms):
            continue
        if any(_matches(lowered, t) for t in cue.terms) or (cue.min_chemicals and n_chemicals >= cue.min_chemicals):
            fired.append(cue)
    return fired


def expand_query_with_cues(query: str, glossary: list[GlossaryEntry],
                           alias_index: dict | None = None) -> tuple[str, list[GlossaryEntry], list[str]]:
    """Glossary expansion (expand_query) + intent-cue expansion. Returns
    (expanded_query, matched_glossary_entries, fired_cue_names)."""
    expanded, matched = expand_query(query, glossary)
    cues = detect_cues(query, glossary, alias_index)
    if cues:
        expanded = f"{expanded} [{'; '.join(c.expansion for c in cues)}]"
    return expanded, matched, [c.name for c in cues]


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
    """HF repo of a fastembed model: dense, sparse or cross-encoder (reranker) list."""
    from fastembed import SparseTextEmbedding, TextEmbedding
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    for cls in (TextEmbedding, SparseTextEmbedding, TextCrossEncoder):
        try:
            models_list = cls.list_supported_models()
        except Exception:                                  # pragma: no cover - fastembed API drift
            continue
        for m in models_list:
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
# Sparse (lexical) channel for hybrid search
# ---------------------------------------------------------------------------

TOKEN_HASH_SPARSE_NAME = "token-hash-bm25"
_STOPWORDS = frozenset("""a an the is are was were be been of to in on at for and or but if it this that
with from by as what which who how when where can do does did i my me we our you your will should
would could not no yes am please tell me ka ki ke ko hai hain kya se me mein par aur bhi
का की के को से में मैं है हैं था थी थे क्या पर और भी तो ही यह वह ये वो इस उस ने लिए कर करें करूँ
सकता सकती सकते हूँ हूं मेरा मेरी मेरे हम हमारा कितना कितनी कितने कब कैसे कहाँ कहां क्यों जो कि
नहीं ना या एक अब आज कल गया गई गए रहा रही रहे होगा होगी
आहे आहेत का ची चा चे च्या ला ने मध्ये मी माझा माझी माझे आम्ही तर व किती कधी कसे कुठे नाही काय
ఏ ఈ ఆ నా మా మరియు కూడా ఎంత ఎప్పుడు ఎలా ఎక్కడ ఏమి లో కి కు ని
ஒரு இந்த அந்த என் எனது நான் நாம் மற்றும் எவ்வளவு எப்போது எப்படி எங்கே என்ன இல் க்கு""".split())


@dataclass(frozen=True)
class SparseVec:
    indices: list[int]
    values: list[float]


class TokenHashSparseEncoder:
    """Deterministic BM25-style sparse vectors, download-free, identical in CI and production.

    Tokens: normalised (NFC + casefold) words of any script, minus a small stopword list; an
    Indic word also yields its stem (trailing vowel signs dropped) and a 4-code-point prefix
    term, so कांदा / कांद्या and காப்பீடு / காப்பீட்டு share a term. Each token is hashed to a uint32 index (blake2b).
    Passages get BM25 term-frequency saturation (k1=1.2, b=0.75, avgdl over the indexed corpus);
    a query gets weight 1 per distinct token. The IDF half of BM25 is applied by Qdrant
    (SparseVectorParams(modifier=IDF)), so document frequencies always match the live collection.

    Why it matters here: exact words the dense model blurs - chemical names (Florimectin),
    "DAP", "KCC", Devanagari policy words - get their own strong signal.
    """

    name = TOKEN_HASH_SPARSE_NAME

    def __init__(self, k1: float = 1.2, b: float = 0.75):
        self.k1, self.b = k1, b

    @staticmethod
    def tokens(text: str) -> list[str]:
        out: list[str] = []
        for word in _TOKEN.findall(dh.normalise_text(text)):
            if word in _STOPWORDS or (word.isascii() and len(word) < 2):
                continue
            out.append(word)
            if not word.isascii():
                stem = word
                while len(stem) > 3 and unicodedata.category(stem[-1]).startswith("M"):
                    stem = stem[:-1]
                if stem != word:
                    out.append(stem)
                # Light prefix stemmer: inflection in these scripts also changes the stem's end
                # (காப்பீடு -> காப்பீட்டு, कांदा -> कांद्या), so the first 4 code points are
                # a second, coarser term shared by the inflected forms.
                # (Plain token, so it also meets the short stem of the base form.)
                if len(word) > 4 and word[:4] not in (word, stem):
                    out.append(word[:4])
        return out

    @staticmethod
    def _index(token: str) -> int:
        import hashlib

        return int.from_bytes(hashlib.blake2b(token.encode("utf-8"), digest_size=4).digest(), "little")

    def _vector(self, weights: dict[int, float]) -> SparseVec:
        indices = sorted(weights)
        return SparseVec(indices, [round(weights[i], 6) for i in indices])

    def embed_passages(self, texts: list[str]) -> list[SparseVec]:
        docs = [self.tokens(t) for t in texts]
        avgdl = (sum(len(d) for d in docs) / len(docs)) if docs else 1.0
        avgdl = avgdl or 1.0
        out = []
        for toks in docs:
            tf: dict[int, int] = {}
            for t in toks:
                idx = self._index(t)
                tf[idx] = tf.get(idx, 0) + 1
            norm = self.k1 * (1 - self.b + self.b * len(toks) / avgdl)
            out.append(self._vector({i: n * (self.k1 + 1) / (n + norm) for i, n in tf.items()}))
        return out

    def embed_queries(self, texts: list[str]) -> list[SparseVec]:
        return [self._vector({self._index(t): 1.0 for t in self.tokens(text)}) for text in texts]


class FastembedSparseEncoder:
    """A fastembed sparse model (e.g. Qdrant/bm25, prithivida/Splade_PP_en_v1). Optional."""

    def __init__(self, model_name: str):
        from fastembed import SparseTextEmbedding

        self.name = model_name
        self._model = SparseTextEmbedding(model_name, cache_dir=str(settings.EMBED_CACHE_DIR))

    @staticmethod
    def _conv(e) -> SparseVec:
        return SparseVec([int(i) for i in e.indices], [float(v) for v in e.values])

    def embed_passages(self, texts: list[str]) -> list[SparseVec]:
        return [self._conv(e) for e in self._model.embed(texts)]

    def embed_queries(self, texts: list[str]) -> list[SparseVec]:
        return [self._conv(e) for e in self._model.query_embed(texts)]


def get_sparse_encoder(name: str | None = None):
    """name: force the encoder an existing index was built with (from the payload).
    Default: SPARSE_MODEL (token-hash). A fastembed sparse model is used only when cached or
    downloads are allowed, never offline; anything else falls back to token-hash."""
    import logging

    from src import models_config as mc

    wanted = name or mc.sparse_model()
    if wanted in ("token-hash", TOKEN_HASH_SPARSE_NAME) or (mc.offline() and not name):
        return TokenHashSparseEncoder()
    try:
        if name or is_model_cached(wanted) or mc.embed_allow_download():
            return FastembedSparseEncoder(wanted)
    except Exception as exc:
        logging.getLogger("kisanvaani.embed").warning(
            "sparse model %s unavailable (%s); using token-hash", wanted, exc)
    return TokenHashSparseEncoder()


# ---------------------------------------------------------------------------
# Cross-encoder reranker
# ---------------------------------------------------------------------------

class CrossEncoderReranker:
    """fastembed TextCrossEncoder (ONNX, no PyTorch): scores (query, passage) pairs jointly,
    which a bi-encoder cannot. Default BAAI/bge-reranker-v2-m3, multilingual."""

    def __init__(self, model_name: str):
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.name = model_name
        self._model = TextCrossEncoder(model_name, cache_dir=str(settings.EMBED_CACHE_DIR))

    def score(self, query: str, passages: list[str]) -> list[float]:
        return [float(s) for s in self._model.rerank(query, passages)]


def get_reranker():
    """The reranker for this environment, or None (bypass).

    None when: CI / KISANVAANI_OFFLINE, USE_RERANKER=false, or the weights are not cached and
    RERANK_DOWNLOAD is not set (bge-reranker-v2-m3 is ~2.3 GB; never fetched implicitly), or the
    model fails to load. Search quality then falls back to RRF fusion order."""
    import logging

    from src import models_config as mc

    if not mc.use_reranker():
        return None
    model = mc.reranker_model()
    try:
        if is_model_cached(model) or mc.rerank_download():
            return CrossEncoderReranker(model)
    except Exception as exc:
        logging.getLogger("kisanvaani.embed").warning("reranker %s unavailable (%s); bypassed", model, exc)
    return None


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


_AUTO = object()
DENSE, SPARSE = "dense", "sparse"


def _chemical_alias_index() -> dict | None:
    try:
        return dh.build_chemical_alias_index(dh.load_table("chemicals"))
    except Exception:                                      # data pack missing: cue still works on words
        return None


class KnowledgeStore:
    """Qdrant-backed chunk store.

    mode "hybrid" (every index built by rebuild() since Phase 3.1): named vectors
        "dense"  - the embedder (bge-m3 / e5-large / hashing), cosine
        "sparse" - the sparse encoder (token-hash BM25 by default), IDF applied by Qdrant
    search() prefetches the top HYBRID_PREFETCH candidates from each channel (same payload
    filter), fuses them with Reciprocal Rank Fusion, and - if a cross-encoder is available -
    reranks the top RERANK_CANDIDATES before cutting to top_k.

    mode "dense": an older index with one unnamed vector (Phase 2). Still searchable, dense only,
    so an un-reindexed deployment keeps working until scripts/ingest.py is re-run.
    """

    def __init__(self, client, embedder: Embedder, collection: str = settings.COLLECTION,
                 sparse=_AUTO, reranker=_AUTO, mode: str = "hybrid"):
        self.client = client
        self.embedder = embedder
        self.collection = collection
        self.mode = mode
        self.sparse = (get_sparse_encoder() if sparse is _AUTO else sparse) if mode == "hybrid" else None
        self.reranker = get_reranker() if reranker is _AUTO else reranker
        self.glossary = load_glossary()
        self.alias_index = _chemical_alias_index()

    @classmethod
    def open_existing(cls, client, collection: str = settings.COLLECTION, reranker=_AUTO) -> "KnowledgeStore":
        """Open an index built earlier (e.g. by the ingestor container) with the SAME embedder
        and sparse encoder it was built with, read from the points' payload. Querying a bge-m3
        index with a hashing vector would silently return garbage, so nothing is guessed."""
        points, _ = client.scroll(collection, limit=1, with_payload=True)
        if not points:
            raise RuntimeError(f"collection {collection!r} is empty: run scripts/ingest.py")
        payload = points[0].payload
        vectors = client.get_collection(collection).config.params.vectors
        hybrid = isinstance(vectors, dict) and DENSE in vectors
        embedder = get_embedder(payload.get("embedder") or None)
        if not hybrid:
            return cls(client, embedder, collection, sparse=None, reranker=reranker, mode="dense")
        return cls(client, embedder, collection,
                   sparse=get_sparse_encoder(payload.get("sparse_encoder") or TOKEN_HASH_SPARSE_NAME),
                   reranker=reranker, mode="hybrid")

    def describe(self) -> dict:
        """What this store searches with (for /health, ingest logs and eval reports)."""
        return {"mode": self.mode,
                "embedder": getattr(self.embedder, "name", "unknown"),
                "sparse": getattr(self.sparse, "name", None),
                "fusion": "rrf" if self.mode == "hybrid" else None,
                "reranker": getattr(self.reranker, "name", None)}

    # ---- indexing ------------------------------------------------------------
    def rebuild(self, documents: list[dict]) -> int:
        """Recreate the collection (named dense + sparse vectors) and index every chunk.
        Returns the number of chunks. Each document dict carries the manifest fields plus
        'text' and 'extraction'."""
        from qdrant_client import models

        if self.sparse is None:
            self.sparse = get_sparse_encoder()
        self.mode = "hybrid"
        if self.client.collection_exists(self.collection):
            self.client.delete_collection(self.collection)
        self.client.create_collection(
            self.collection,
            vectors_config={DENSE: models.VectorParams(size=self.embedder.dim,
                                                       distance=models.Distance.COSINE)},
            sparse_vectors_config={SPARSE: models.SparseVectorParams(modifier=models.Modifier.IDF)})
        # Speeds up the is_current filter on the Qdrant server. Embedded local mode ignores
        # payload indexes and warns about it, so the warning is silenced there.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            self.client.create_payload_index(self.collection, "is_current",
                                             models.PayloadSchemaType.BOOL)
            self.client.create_payload_index(self.collection, "doc_id",
                                             models.PayloadSchemaType.KEYWORD)

        records: list[tuple[dict, int, str]] = []
        for doc in documents:
            chunks = chunk_text(doc["text"])
            doc["chunks"] = len(chunks)
            records.extend((doc, i, chunk) for i, chunk in enumerate(chunks))
        # The title goes into the embedded text so every chunk knows which document it is from.
        texts = [f"{doc['title']}\n{chunk}" for doc, _, chunk in records]
        dense = self.embedder.embed_passages(texts)
        sparse = self.sparse.embed_passages(texts)     # one batch: BM25 avgdl over the whole corpus
        points = []
        for (doc, i, chunk), dvec, svec in zip(records, dense, sparse):
            payload = {k: doc[k] for k in (
                "doc_id", "title", "path", "format", "language", "domain", "state", "crop",
                "version", "effective_from", "supersedes", "superseded_by", "is_current",
                "extraction")}
            payload.update(chunk_index=i, text=chunk,
                           embedder=getattr(self.embedder, "name", "unknown"),
                           sparse_encoder=self.sparse.name)
            points.append(models.PointStruct(
                id=str(uuid.uuid5(_POINT_NAMESPACE, f"{doc['doc_id']}:{i}")),
                vector={DENSE: dvec,
                        SPARSE: models.SparseVector(indices=svec.indices, values=svec.values)},
                payload=payload))
        self.client.upsert(self.collection, points=points, wait=True)
        return len(points)

    # ---- search ----------------------------------------------------------------
    @staticmethod
    def _build_filter(include_superseded: bool, extra_filter: dict | None):
        from qdrant_client import models

        must = [] if include_superseded else [
            models.FieldCondition(key="is_current", match=models.MatchValue(value=True))]
        for key, value in (extra_filter or {}).items():
            if key == "is_current":                  # an explicit is_current filter replaces the default
                must = [c for c in must if c.key != "is_current"]
            values = list(value) if isinstance(value, (list, tuple)) else [value]
            if all(isinstance(v, bool) for v in values):
                if len(set(values)) > 1:             # [True, False] = no restriction (MatchAny has no bools)
                    continue
                match = models.MatchValue(value=values[0])
            else:
                match = models.MatchAny(any=values) if len(values) > 1 else models.MatchValue(value=values[0])
            must.append(models.FieldCondition(key=key, match=match))
        return models.Filter(must=must) if must else None

    def expand(self, query: str) -> tuple[str, list[str]]:
        """Glossary + intent-cue expansion used by search(). Returns (expanded, cue_names)."""
        expanded, _, cues = expand_query_with_cues(query, self.glossary, self.alias_index)
        return expanded, cues

    def sparse_query_text(self, query: str, expanded: str) -> str:
        """What the SPARSE channel searches for: exact, known vocabulary only.

        = Latin-script words of the question (DAP, KCC, Florimectin, English words)
        + native glossary terms the question matched (कांदा, गुलाबी सुंडी, ...)
        + canonical names of chemicals mentioned under any alias (लाल दवा -> Endovane 35 EC)
        + the glossary / intent-cue expansion (English policy vocabulary).
        Free-form native-script words are left to the dense model: the corpus has ONE Hindi and
        ONE Marathi document, so with IDF any Hindi function or content word ("फसल", "दिनों")
        would pull the Hindi soybean guide above the English policy that actually answers
        (measured: golden-set Hindi recall@1 fell 1.00 -> 0.56 before this rule).
        """
        _, matched = expand_query(query, self.glossary)
        parts = [w for w in _TOKEN.findall(query) if w.isascii()]
        parts += [g.term for g in matched]
        if self.alias_index:
            parts += sorted(dh.find_chemicals_in_text(query, self.alias_index))
        parts.append(expanded[len(query):] if expanded.startswith(query) else expanded)
        return " ".join(parts)

    def _query(self, expanded: str, query_filter, limit: int, sparse_text: str | None = None):
        """Dense-only (legacy index) or hybrid prefetch + RRF."""
        from qdrant_client import models

        dense = self.embedder.embed_queries([expanded])[0]
        if self.mode != "hybrid":
            return self.client.query_points(self.collection, query=dense, query_filter=query_filter,
                                            limit=limit, with_payload=True).points
        from src import models_config as mc

        svec = self.sparse.embed_queries([sparse_text if sparse_text is not None else expanded])[0]
        prefetch_n = max(mc.hybrid_prefetch(), limit)
        prefetch = [models.Prefetch(query=dense, using=DENSE, limit=prefetch_n, filter=query_filter)]
        if svec.indices:                             # a query of only stopwords has no sparse terms
            prefetch.append(models.Prefetch(
                query=models.SparseVector(indices=svec.indices, values=svec.values),
                using=SPARSE, limit=prefetch_n, filter=query_filter))
        return self.client.query_points(
            self.collection, prefetch=prefetch, query=models.FusionQuery(fusion=models.Fusion.RRF),
            query_filter=query_filter, limit=limit, with_payload=True).points

    def _rerank(self, query: str, points: list) -> list:
        """Cross-encoder re-scoring of the fused candidates; the score becomes the rerank score.
        Any runtime failure keeps the fused order (a reranker must never take search down)."""
        import logging

        try:
            scores = self.reranker.score(query, [f"{p.payload['title']}\n{p.payload['text']}" for p in points])
        except Exception as exc:
            logging.getLogger("kisanvaani.embed").warning("rerank failed (%s); keeping RRF order", exc)
            return points
        order = sorted(range(len(points)), key=lambda i: -scores[i])
        out = []
        for i in order:
            p = points[i]
            try:
                p.score = scores[i]
            except Exception:                            # pragma: no cover - immutable point model
                pass
            out.append(p)
        return out

    def search(self, query: str, top_k: int = 5, include_superseded: bool = False,
               extra_filter: dict | None = None) -> list[SearchHit]:
        """Hybrid search over chunks (dense + sparse, RRF, optional cross-encoder rerank).

        include_superseded=False (default): only is_current documents are searched.
        Pass True only for explicit history questions (see is_historical_query).
        extra_filter: optional {payload_key: value | [values]} ANDed into the filter, e.g.
        {"domain": "schemes"} or {"is_current": [True, False]} (a list means "any of").
        The filter is applied inside BOTH prefetch channels, so superseded chunks can never
        enter the fusion.
        """
        from src import models_config as mc

        expanded, _ = self.expand(query)
        query_filter = self._build_filter(include_superseded, extra_filter)
        limit = max(top_k, mc.rerank_candidates()) if self.reranker else top_k
        points = self._query(expanded, query_filter, limit, self.sparse_query_text(query, expanded))
        if self.reranker and len(points) > 1:
            points = self._rerank(query, points)
        return [_hit(p) for p in points[:top_k]]

    def search_in_document(self, doc_id: str, query: str, top_k: int = 3) -> list[SearchHit]:
        """Best chunks of ONE document, chosen by doc_id (domain routing, not similarity).

        Used to attach a policy (e.g. KB-COOP-SAFE-EN for every spray answer) even when the
        question's wording would not retrieve it: the doc is fixed, only the section is ranked.
        Superseded docs are allowed here because the caller named the doc explicitly.
        Deliberately dense-only with glossary expansion (no intent cues): the cue text would
        pull every section of a policy towards the same generic paragraph.
        """
        from qdrant_client import models

        expanded, _ = expand_query(query, self.glossary)
        doc_filter = models.Filter(
            must=[models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc_id))])
        result = self.client.query_points(
            self.collection, query=self.embedder.embed_queries([expanded])[0],
            using=DENSE if self.mode == "hybrid" else None,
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
