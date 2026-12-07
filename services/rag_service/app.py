"""
rag-service — owns the vector index. FastAPI, port 8001 (internal).

    POST /search                  {"query", "top_k", "include_superseded"}  -> {"hits": [...]}
    POST /search_in_document      {"doc_id", "query", "top_k"}              -> {"hits": [...]}
    GET  /documents/{doc_id}/chunks                                          -> {"hits": [...]}
    GET  /health

The index is opened with the embedder it was built with (KnowledgeStore.open_existing), so the
ingestor and this service can never disagree about vectors. If the collection is missing it is
built from the data pack on startup (src.runtime.build_local_store).
"""

from __future__ import annotations

import threading
from contextlib import asynccontextmanager
from dataclasses import asdict

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from src import models_config as mc


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(5, ge=1, le=50)
    include_superseded: bool = False


class DocSearchRequest(BaseModel):
    doc_id: str
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(3, ge=1, le=50)


def create_app(store=None) -> FastAPI:
    mc.load_dotenv()
    state = {"store": store, "error": None}
    lock = threading.Lock()

    def get_store():
        if state["store"] is None:
            with lock:
                if state["store"] is None:
                    from src.runtime import build_local_store

                    state["store"] = build_local_store()
        return state["store"]

    @asynccontextmanager
    async def lifespan(_app):
        try:
            get_store()
        except Exception as exc:
            state["error"] = f"{type(exc).__name__}: {exc}"
        yield

    app = FastAPI(title="KisanVaani rag-service", version="3.0", lifespan=lifespan)

    def hits(items) -> dict:
        return {"hits": [asdict(h) for h in items]}

    @app.get("/health")
    def health():
        s = state["store"]
        if s is None:
            return JSONResponse({"status": "error" if state["error"] else "starting", "service": "rag",
                                 "error": state["error"]}, status_code=503)
        d = s.describe()
        return {"status": "ok", "service": "rag", "collection": s.collection, "embedder": s.embedder.name,
                "search_mode": d["mode"], "sparse": d["sparse"], "fusion": d["fusion"],
                "reranker": d["reranker"] or "off", "points": s.client.count(s.collection).count}

    @app.post("/search")
    def search(req: SearchRequest):
        return hits(get_store().search(req.query, top_k=req.top_k, include_superseded=req.include_superseded))

    @app.post("/search_in_document")
    def search_in_document(req: DocSearchRequest):
        return hits(get_store().search_in_document(req.doc_id, req.query, top_k=req.top_k))

    @app.get("/documents/{doc_id}/chunks")
    def chunks(doc_id: str):
        found = get_store().get_document_chunks(doc_id)
        if not found:
            raise HTTPException(404, f"no chunks for {doc_id}")
        return hits(found)

    return app


app = create_app()
