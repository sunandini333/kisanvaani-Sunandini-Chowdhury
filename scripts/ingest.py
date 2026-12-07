"""
ingest.py — load the whole data pack into the relational DB and the vector DB.

Run from the repo root (locally: SQLite + embedded Qdrant under data/):
    python scripts/ingest.py
In Docker the `ingestor` service runs the same command against PostgreSQL + Qdrant server.

Steps
-----
1. structured/*.csv  -> SQL tables with hygiene flags + view order_ledger_reconciliation
2. knowledge/**      -> text (PyMuPDF / python-docx / markdown / Tesseract OCR at 300 DPI)
                     -> chunks + multilingual embeddings -> Qdrant collection
                     -> one row per document in SQL table knowledge_documents
Idempotent: tables and the collection are rebuilt from scratch on every run.
Exit code 0 = everything loaded; any exception exits non-zero so Docker shows the failure.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from src import data_hygiene as dh  # noqa: E402
from src import db, settings  # noqa: E402
from src.extraction import extract_document  # noqa: E402
from src.knowledge_store import KnowledgeStore, get_embedder, load_manifest, open_qdrant_client  # noqa: E402

log = logging.getLogger("kisanvaani.ingest")


def extract_all_documents() -> list[dict]:
    """One dict per manifest row: manifest metadata + extracted text + extraction method."""
    documents = []
    for row in load_manifest().to_dict(orient="records"):
        extracted = extract_document(dh.DATA_PACK / row["path"], row["format"], row["language"])
        if extracted.chars == 0:
            raise RuntimeError(f"{row['doc_id']}: no text extracted ({extracted.method})")
        documents.append({**row, "text": extracted.text, "extraction": extracted.method})
        log.info("extracted %-18s %-12s %5d chars  current=%s", row["doc_id"], extracted.method,
                 extracted.chars, row["is_current"])
    return documents


def registry_rows(documents: list[dict]) -> list[dict]:
    """Rows for the SQL knowledge_documents table."""
    import datetime as dt

    keys = ("doc_id", "path", "title", "format", "language", "domain", "state", "crop", "version",
            "supersedes", "superseded_by", "is_current", "extraction", "chunks")
    return [{**{k: d[k] for k in keys},
             "effective_from": dt.date.fromisoformat(d["effective_from"]),
             "chars": len(d["text"].strip())} for d in documents]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--skip-vectors", action="store_true",
                        help="only load the SQL tables (fast; no embedding model needed)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    started = time.monotonic()
    log.info("clock now=%s", dh.get_now().isoformat())

    engine = db.get_engine()
    counts = db.ingest_structured(engine)
    log.info("SQL %s: %d tables, %d rows, view %s created", engine.url.get_backend_name(),
             len(counts), sum(counts.values()), db.RECONCILIATION_VIEW)

    if not args.skip_vectors:
        documents = extract_all_documents()
        client = open_qdrant_client()
        store = KnowledgeStore(client, get_embedder(), reranker=None)   # rerank is query-time only
        n_chunks = store.rebuild(documents)
        db.write_document_registry(engine, registry_rows(documents))
        log.info("vector DB: %d documents, %d chunks in collection '%s' (%s), hybrid: dense %s "
                 "(dim %d) + sparse %s (IDF), fused with RRF at query time",
                 len(documents), n_chunks, settings.COLLECTION,
                 settings.QDRANT_URL or settings.QDRANT_PATH, store.embedder.name,
                 store.embedder.dim, store.sparse.name)
        client.close()

    log.info("ingestion complete in %.1fs", time.monotonic() - started)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
