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
    """A fresh embedded-Qdrant index of the 12 documents.

    The embedder follows src/models_config.py: bge-m3 or multilingual-e5 when the weights are
    on disk, the deterministic hashing embedder in CI (CI=true), so CI never downloads ~2 GB."""
    from src.knowledge_store import KnowledgeStore, get_embedder, open_qdrant_client

    client = open_qdrant_client(url=None, path=tmp_path_factory.mktemp("qdrant"))
    store = KnowledgeStore(client, get_embedder())
    store.rebuild([dict(d) for d in documents])
    yield store
    client.close()


@pytest.fixture(scope="session")
def eval_questions() -> dict[str, dict]:
    path = REPO_ROOT / "eval" / "eval_questions_extended.csv"
    with open(path, encoding="utf-8", newline="") as fh:
        return {row["qid"]: row for row in csv.DictReader(fh)}


# ---------------------------------------------------------------------------
# Phase 3: orchestrator / services. A SEPARATE database, because answering questions opens
# escalation tickets, and tickets grant experts access: the Phase-2 RBAC tests must keep
# seeing the pristine `engine` above.
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def app_engine(tmp_path_factory):
    from src.escalation import ensure_tables

    path = tmp_path_factory.mktemp("appdb") / "app.db"
    eng = db.get_engine(f"sqlite:///{path.as_posix()}")
    db.ingest_structured(eng)
    ensure_tables(eng)
    yield eng
    eng.dispose()


@pytest.fixture(scope="session")
def retriever(knowledge_store):
    from src.retrieval import DocumentRetriever, LocalBackend

    return DocumentRetriever(LocalBackend(knowledge_store))


@pytest.fixture(scope="session")
def orchestrator(app_engine, retriever):
    """Template LLM (no network), in-process vision: fully deterministic."""
    from src.llm import LLMRouter
    from src.orchestrator import Orchestrator
    from src.vision import VisionService

    return Orchestrator(app_engine, retriever, llm=LLMRouter("template"), vision=VisionService())


@pytest.fixture(scope="session")
def runtime(app_engine, retriever, orchestrator):
    from src.runtime import Runtime
    from src.voice import MockSTT, TextOnlyTTS

    return Runtime(app_engine, retriever, orchestrator, orchestrator.vision, MockSTT(), TextOnlyTTS())
