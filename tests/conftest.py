"""
Shared pytest fixtures. Every test session builds its OWN database and vector index in a temp
folder, so tests never depend on Docker, on a previous ingest run, or on each other.
"""

from __future__ import annotations

import csv
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

# The fixed eval clock, set before any src module reads it.
os.environ["APP_FIXED_NOW"] = "2026-12-01T21:30:00+05:30"

from src import db  # noqa: E402


@pytest.fixture(scope="session")
def engine(tmp_path_factory):
    """SQLite DB with all 17 tables (hygiene flags included) + the reconciliation view."""
    path = tmp_path_factory.mktemp("db") / "test.db"
    eng = db.get_engine(f"sqlite:///{path.as_posix()}")
    db.ingest_structured(eng)
    yield eng
    eng.dispose()


@pytest.fixture(scope="session")
def documents():
    """All 12 knowledge documents extracted exactly as scripts/ingest.py does (incl. OCR)."""
    from scripts.ingest import extract_all_documents
    return extract_all_documents()


@pytest.fixture(scope="session")
def knowledge_store(tmp_path_factory, documents):
    """A fresh embedded-Qdrant index of the 12 documents (uses the multilingual-e5 model)."""
    from src.knowledge_store import Embedder, KnowledgeStore, open_qdrant_client

    client = open_qdrant_client(url=None, path=tmp_path_factory.mktemp("qdrant"))
    store = KnowledgeStore(client, Embedder())
    store.rebuild([dict(d) for d in documents])
    yield store
    client.close()


@pytest.fixture(scope="session")
def eval_questions() -> dict[str, dict]:
    path = REPO_ROOT / "eval" / "eval_questions_extended.csv"
    with open(path, encoding="utf-8", newline="") as fh:
        return {row["qid"]: row for row in csv.DictReader(fh)}
