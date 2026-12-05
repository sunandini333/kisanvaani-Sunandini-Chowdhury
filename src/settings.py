"""
settings.py — every environment-dependent setting in one place.

Local default: SQLite file + embedded Qdrant folder under data/, so the project runs and the
tests pass without Docker. In Docker, docker-compose.yml sets DATABASE_URL (PostgreSQL 16) and
QDRANT_URL (Qdrant server), and the same code talks to the real services.
"""

from __future__ import annotations

import os
import platform
from pathlib import Path

from src.data_hygiene import REPO_ROOT

# Local runtime state (SQLite file, embedded Qdrant) lives OUTSIDE the repo: the repo sits in a
# Google Drive folder, and SQLite on a cloud-synced filesystem was observed to give
# intermittent stale reads during re-ingestion (file locking is not reliable there).
DATA_DIR = Path(os.getenv("KISANVAANI_STATE_DIR", str(Path.home() / ".kisanvaani")))

# --- Relational DB ---------------------------------------------------------------
# SQLAlchemy URL. Docker: postgresql+psycopg://kisanvaani:kisanvaani@db:5432/kisanvaani
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{(DATA_DIR / 'kisanvaani.db').as_posix()}")

# --- Vector DB -------------------------------------------------------------------
# If QDRANT_URL is set we use the Qdrant server; otherwise Qdrant's embedded local mode,
# which stores the collection in a folder (same API, no server needed).
QDRANT_URL = os.getenv("QDRANT_URL") or None
QDRANT_PATH = Path(os.getenv("QDRANT_PATH", str(DATA_DIR / "qdrant")))
COLLECTION = os.getenv("QDRANT_COLLECTION", "knowledge_chunks")

# --- Embeddings --------------------------------------------------------------------
# Default BAAI/bge-m3 (fallbacks: multilingual-e5-large, then a hashing embedder; see
# src/models_config.py and knowledge_store.get_embedder). Both run through
# fastembed (ONNX Runtime): no PyTorch needed, deterministic on CPU.
EMBED_MODEL = os.getenv("EMBED_MODEL", "BAAI/bge-m3")
# Model weights (~2 GB) live outside the Google-Drive-synced repo.
EMBED_CACHE_DIR = Path(os.getenv("EMBED_CACHE_DIR", str(Path.home() / ".cache" / "fastembed")))

# --- OCR -----------------------------------------------------------------------------
OCR_DPI = 300
_WINDOWS_TESSERACT = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")


def tesseract_cmd() -> str | None:
    """Path to the tesseract binary: TESSERACT_CMD env var, else the Windows default install,
    else None (meaning "tesseract is on PATH", as in the Docker image)."""
    if os.getenv("TESSERACT_CMD"):
        return os.environ["TESSERACT_CMD"]
    if platform.system() == "Windows" and _WINDOWS_TESSERACT.exists():
        return str(_WINDOWS_TESSERACT)
    return None
