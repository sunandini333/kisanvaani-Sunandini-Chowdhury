"""
models_config.py — the five models KisanVaani uses, and when each one falls back offline.

    1. STT        Sarvam saaras:v3        (SARVAM_API_KEY)      -> MockSTT (uses the typed hint)
    2. TTS        Sarvam bulbul:v3        (SARVAM_API_KEY)      -> text-only answer, no audio
    3. Embedding  BAAI/bge-m3 (ONNX)      (weights on disk)     -> multilingual-e5-large if cached
                                                                -> HashingEmbedder (no download)
    4. LLM        Gemini 2.5 Flash / Groq Llama-3.3-70B         -> deterministic templates
    5. Photo      OpenCV quality gate + EfficientNet-B0 ONNX    -> colour-statistics heuristic

Every value is read from the environment at CALL time (not import time), so tests can switch
modes with monkeypatch and a container picks up its .env without code changes.

Offline mode (CI=true or KISANVAANI_OFFLINE=true) forces every fallback: no network call and no
model download ever happens in CI, whatever keys happen to be set.
"""

from __future__ import annotations

import os
from pathlib import Path

from src.data_hygiene import REPO_ROOT

LANGUAGES = ("en", "hi", "hi-en", "mr", "te", "ta")

# Sarvam BCP-47 codes. Code-mixed Hinglish is sent as hi-IN: saaras handles code-switching.
SARVAM_LANGUAGE_CODES = {"en": "en-IN", "hi": "hi-IN", "hi-en": "hi-IN", "mr": "mr-IN",
                         "te": "te-IN", "ta": "ta-IN"}


def load_dotenv(path: Path | None = None) -> int:
    """Read KEY=VALUE lines from the repo's .env into os.environ (never overriding a variable
    that is already set, never in CI). No python-dotenv dependency. Returns keys loaded."""
    path = path or REPO_ROOT / ".env"
    if env_flag("CI") or not path.is_file():
        return 0
    loaded = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
            loaded += 1
    return loaded


def _env(name: str, default: str = "") -> str:
    """An unset OR empty variable means the default (so `KEY=` in .env is harmless)."""
    value = (os.getenv(name) or "").strip()
    return value or default


def env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def is_ci() -> bool:
    return env_flag("CI")


def offline() -> bool:
    """True when no external call or download may happen (CI, or explicitly offline)."""
    return is_ci() or env_flag("KISANVAANI_OFFLINE")


def http_timeout() -> float:
    return float(_env("HTTP_TIMEOUT_SECONDS", "20"))


# ---- 1 + 2. Sarvam speech -----------------------------------------------------------------

def sarvam_api_key() -> str:
    return _env("SARVAM_API_KEY")


def sarvam_base_url() -> str:
    return _env("SARVAM_BASE_URL", "https://api.sarvam.ai").rstrip("/")


def sarvam_stt_model() -> str:
    return _env("SARVAM_STT_MODEL", "saaras:v3")


def sarvam_stt_mode() -> str:
    """Optional saaras mode (e.g. 'transcribe' or 'codemix'); empty = API default."""
    return _env("SARVAM_STT_MODE")


def sarvam_tts_model() -> str:
    return _env("SARVAM_TTS_MODEL", "bulbul:v3")


def sarvam_tts_speaker() -> str:
    return _env("SARVAM_TTS_SPEAKER")


def sarvam_tts_max_chars() -> int:
    return int(_env("SARVAM_TTS_MAX_CHARS", "1500"))


def speech_enabled() -> bool:
    return bool(sarvam_api_key()) and not offline()


# ---- 3. Embeddings ------------------------------------------------------------------------

def embed_backend() -> str:
    """auto | fastembed | hash. auto = hash in CI, else the best model present on disk."""
    return _env("EMBED_BACKEND", "auto").lower()


def embed_model() -> str:
    return _env("EMBED_MODEL", "BAAI/bge-m3")


def embed_fallback_model() -> str:
    return _env("EMBED_FALLBACK_MODEL", "intfloat/multilingual-e5-large")


def embed_allow_download() -> bool:
    """Download missing weights? Off by default locally (bge-m3 is ~2.3 GB); on in Docker."""
    return env_flag("EMBED_DOWNLOAD", False) and not offline()


def embed_cache_dir() -> Path:
    return Path(_env("EMBED_CACHE_DIR", str(Path.home() / ".cache" / "fastembed")))


# ---- 3b. Hybrid retrieval: sparse channel, fusion, reranker -------------------------------

def sparse_model() -> str:
    """token-hash (default: script-agnostic BM25 over hashed word tokens, no download, same in
    CI) or a fastembed sparse model name such as Qdrant/bm25 (used only if cached or
    EMBED_DOWNLOAD=true, and never offline)."""
    return _env("SPARSE_MODEL", "token-hash")


def hybrid_prefetch() -> int:
    """Candidates taken from EACH of the dense and sparse channels before RRF fusion."""
    return int(_env("HYBRID_PREFETCH", "20"))


def use_reranker() -> bool:
    """Cross-encoder reranking on/off. Always off offline / in CI (no model download)."""
    return env_flag("USE_RERANKER", True) and not offline()


def reranker_model() -> str:
    return _env("RERANKER_MODEL", "BAAI/bge-reranker-v2-m3")


def rerank_download() -> bool:
    """Download the reranker (~2.3 GB for bge-reranker-v2-m3) if it is not cached."""
    return env_flag("RERANK_DOWNLOAD", False) and not offline()


def rerank_candidates() -> int:
    """How many RRF-fused candidates the cross-encoder re-scores (top_k are returned)."""
    return int(_env("RERANK_CANDIDATES", "15"))


# ---- 4. LLM -------------------------------------------------------------------------------

def gemini_api_key() -> str:
    return _env("GEMINI_API_KEY")


def gemini_model() -> str:
    return _env("GEMINI_MODEL", "gemini-2.5-flash")


def gemini_base_url() -> str:
    return _env("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com").rstrip("/")


def groq_api_key() -> str:
    return _env("GROQ_API_KEY")


def groq_model() -> str:
    return _env("GROQ_MODEL", "llama-3.3-70b-versatile")


def groq_base_url() -> str:
    return _env("GROQ_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")


def llm_provider() -> str:
    """gemini | groq | template. 'auto' (default) picks the first provider with a key."""
    choice = _env("LLM_PROVIDER", "auto").lower()
    if offline() or choice in {"template", "none", "off"}:
        return "template"
    if choice == "gemini":
        return "gemini" if gemini_api_key() else "template"
    if choice == "groq":
        return "groq" if groq_api_key() else "template"
    if gemini_api_key():
        return "gemini"
    if groq_api_key():
        return "groq"
    return "template"


# ---- 5. Photo model -----------------------------------------------------------------------

def vision_model_path() -> Path:
    return Path(_env("VISION_MODEL_PATH", str(REPO_ROOT / "models" / "efficientnet_b0_plant.onnx")))


def vision_labels_path() -> Path:
    return Path(_env("VISION_LABELS_PATH", str(REPO_ROOT / "models" / "efficientnet_b0_plant.labels.txt")))


def vision_min_confidence() -> float:
    """Below this, a diagnosis is never answered alone: it goes to a crop expert."""
    return float(_env("VISION_MIN_CONFIDENCE", "0.75"))


# ---- summary for /health ------------------------------------------------------------------

def describe() -> dict:
    """Which concrete model / fallback each slot resolves to right now (no secrets)."""
    return {
        "offline": offline(),
        "stt": sarvam_stt_model() if speech_enabled() else "mock (no SARVAM_API_KEY or offline)",
        "tts": sarvam_tts_model() if speech_enabled() else "text-only fallback",
        "embedding": {"backend": embed_backend(), "model": embed_model(),
                      "fallback": embed_fallback_model()},
        "retrieval": {"mode": "hybrid dense+sparse RRF", "sparse": sparse_model(),
                      "prefetch": hybrid_prefetch(),
                      "reranker": reranker_model() if use_reranker() else "off",
                      "rerank_candidates": rerank_candidates()},
        "llm": {"provider": llm_provider(), "gemini_model": gemini_model(),
                "groq_model": groq_model()},
        "vision": {"model_path_present": vision_model_path().exists(),
                   "min_confidence": vision_min_confidence()},
    }
