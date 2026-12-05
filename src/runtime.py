"""
runtime.py — build the objects a service needs from the environment, once per process.

    DATABASE_URL     SQLite (default, local) or PostgreSQL (docker-compose). Tables are ingested
                     automatically if the database is empty, so a fresh checkout just works.
    RAG_SERVICE_URL  set (docker-compose gateway): documents come from the rag-service over HTTP.
                     unset: a local Qdrant (QDRANT_URL server, or embedded under QDRANT_PATH);
                     if the collection is missing it is built from the data pack on first start.
    VISION_SERVICE_URL / VOICE_SERVICE_URL   set: the gateway calls those services; unset: in-process.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from sqlalchemy import inspect

from src import data_hygiene as dh
from src import db, settings
from src.escalation import ensure_tables
from src.extraction import extract_document
from src.knowledge_store import KnowledgeStore, get_embedder, load_manifest, open_qdrant_client
from src.orchestrator import Orchestrator
from src.retrieval import DocumentRetriever, HttpBackend, LocalBackend

log = logging.getLogger("kisanvaani.runtime")


def prepare_engine(url: str | None = None):
    engine = db.get_engine(url)
    if "farmers" not in inspect(engine).get_table_names():
        log.info("database empty: ingesting the 17 structured tables")
        db.ingest_structured(engine)
    ensure_tables(engine)
    return engine


def extract_documents_tolerant() -> list[dict]:
    """Like scripts/ingest.extract_all_documents, but a document that cannot be extracted here
    (e.g. no Tesseract for the scanned circular) is skipped with a warning instead of failing."""
    documents = []
    for row in load_manifest().to_dict(orient="records"):
        try:
            extracted = extract_document(dh.DATA_PACK / row["path"], row["format"], row["language"])
        except Exception as exc:
            log.warning("skipping %s: %s", row["doc_id"], exc)
            continue
        if extracted.chars:
            documents.append({**row, "text": extracted.text, "extraction": extracted.method})
    return documents


def build_local_store(client=None, collection: str = settings.COLLECTION) -> KnowledgeStore:
    client = client or open_qdrant_client()
    if client.collection_exists(collection) and client.count(collection).count > 0:
        return KnowledgeStore.open_existing(client, collection)
    store = KnowledgeStore(client, get_embedder(), collection)
    store.rebuild(extract_documents_tolerant())
    return store


def build_retriever() -> DocumentRetriever:
    url = os.getenv("RAG_SERVICE_URL")
    if url:
        return DocumentRetriever(HttpBackend(url))
    return DocumentRetriever(LocalBackend(build_local_store()))


@dataclass
class Runtime:
    engine: object
    docs: DocumentRetriever
    orchestrator: Orchestrator
    vision: object
    stt: object
    tts: object


def build_runtime(engine=None, docs: DocumentRetriever | None = None) -> Runtime:
    from src import models_config
    from src.services_clients import remote_or_local_speech, remote_or_local_vision

    models_config.load_dotenv()

    engine = engine or prepare_engine()
    docs = docs or build_retriever()
    vision = remote_or_local_vision()
    stt, tts = remote_or_local_speech()
    orchestrator = Orchestrator(engine, docs, vision=vision)
    return Runtime(engine, docs, orchestrator, vision, stt, tts)
