"""
gateway — the only public service. FastAPI, port 8000.

    GET  /health                     liveness + which model / fallback each slot uses (no secrets)
    GET  /me                         who the headers identify (role, district, domains)
    POST /chat                       {"text", "language"}                   -> ChatResponse
    POST /voice                      multipart audio (+ language, hint)     -> transcript + answer + speech
    POST /vision                     multipart image (+ text, language)     -> answer for a leaf photo
    GET  /escalations?status=open    the expert queue, filtered by role (src/escalation.py)
    POST /escalations/{id}/resolve   {"resolution"}  experts only; closes the RBAC ticket
    /                                the mobile web app (frontend/)

Identity: header X-User-Id (farmer_id or staff_id) is required. Optional X-User-Role and
X-User-District must match the database, otherwise 403: the client cannot widen its own scope.
This header scheme stands in for real authentication (OTP / SSO), which is out of scope here.

In docker-compose the gateway talks to rag-service, vision-service and voice-service over HTTP
(RAG_SERVICE_URL, VISION_SERVICE_URL, VOICE_SERVICE_URL). Without those variables everything
runs in-process, which is what the tests and a laptop demo use.
"""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src import models_config as mc
from src.escalation import list_escalations, resolve_escalation
from src.rbac import AuthContext, load_auth_context
from src.voice import speakable

log = logging.getLogger("kisanvaani.gateway")

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
LANGUAGES = {"auto", "en", "hi", "hi-en", "mr", "te", "ta"}


class ChatRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    language: str = "auto"


class ResolveRequest(BaseModel):
    resolution: str = Field(min_length=1, max_length=2000)


def create_app(runtime=None) -> FastAPI:
    """runtime: an src.runtime.Runtime (tests inject one); None = build it from the environment."""
    state = {"runtime": runtime, "error": None}
    lock = threading.Lock()

    def get_runtime():
        if state["runtime"] is None:
            with lock:
                if state["runtime"] is None:
                    from src.runtime import build_runtime

                    state["runtime"] = build_runtime()
        return state["runtime"]

    @asynccontextmanager
    async def lifespan(_app):
        try:
            get_runtime()
        except Exception as exc:          # keep serving /health with the reason
            state["error"] = f"{type(exc).__name__}: {exc}"
            log.exception("runtime build failed")
        yield

    app = FastAPI(title="KisanVaani gateway", version="3.0", lifespan=lifespan)

    # ---- identity ---------------------------------------------------------------------------
    def current_user(x_user_id: str | None = Header(default=None),
                     x_user_role: str | None = Header(default=None),
                     x_user_district: str | None = Header(default=None)) -> AuthContext:
        if not x_user_id:
            raise HTTPException(401, "X-User-Id header is required")
        try:
            auth = load_auth_context(get_runtime().engine, x_user_id.strip())
        except PermissionError:
            raise HTTPException(401, "unknown user id")
        if x_user_role and x_user_role.strip() != auth.role:
            raise HTTPException(403, f"user {auth.user_id} is not a {x_user_role}")
        if x_user_district and auth.district and x_user_district.strip().lower() != auth.district.lower():
            raise HTTPException(403, f"user {auth.user_id} is not in district {x_user_district}")
        return auth

    def lang_of(language: str) -> str:
        if language not in LANGUAGES:
            raise HTTPException(422, f"language must be one of {sorted(LANGUAGES)}")
        return language

    async def read_upload(f: UploadFile) -> bytes:
        data = await f.read()
        if not data:
            raise HTTPException(422, "empty upload")
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "upload larger than 10 MB")
        return data

    def answer(text: str, auth: AuthContext, language: str, channel: str, image: bytes | None = None) -> dict:
        try:
            return get_runtime().orchestrator.handle(text, auth.user_id, language, channel,
                                                     image_bytes=image).to_dict()
        except PermissionError as exc:
            raise HTTPException(403, str(exc))
        except ValueError as exc:                      # unreadable photo (in-process vision)
            raise HTTPException(422, str(exc))
        except Exception as exc:                       # remote vision-service rejected the photo
            if getattr(getattr(exc, "response", None), "status_code", None) == 422:
                raise HTTPException(422, "Not a readable image (JPEG/PNG expected)")
            raise

    # ---- endpoints ----------------------------------------------------------------------------
    @app.get("/health")
    def health():
        ok = state["runtime"] is not None and state["error"] is None
        body = {"status": "ok" if ok else "starting" if state["error"] is None else "error",
                "service": "gateway", "models": mc.describe()}
        if state["error"]:
            body["error"] = state["error"]
        if ok:
            rt = state["runtime"]
            body["backends"] = {"docs": type(rt.docs.backend).__name__, "vision": type(rt.vision).__name__,
                                "stt": type(rt.stt).__name__, "tts": type(rt.tts).__name__,
                                "database": rt.engine.dialect.name}
        return JSONResponse(body, status_code=200 if ok else 503)

    @app.get("/me")
    def me(auth: AuthContext = Depends(current_user)):
        return {"user_id": auth.user_id, "role": auth.role, "state": auth.state, "district": auth.district,
                "domains": sorted(auth.domains), "languages": sorted(auth.languages)}

    @app.post("/chat")
    def chat(req: ChatRequest, auth: AuthContext = Depends(current_user)):
        return answer(req.text, auth, lang_of(req.language), "text")

    @app.post("/voice")
    async def voice(audio: UploadFile = File(...), language: str = Form("auto"), hint: str = Form(""),
                    auth: AuthContext = Depends(current_user)):
        lang = lang_of(language)
        data = await read_upload(audio)
        rt = get_runtime()
        transcript = rt.stt.transcribe(data, audio.filename or "audio.webm",
                                       None if lang == "auto" else lang, hint or None)
        if not transcript.text:
            return {"transcript": transcript.to_dict(), "response": None, "speech": None}
        response = answer(transcript.text, auth, transcript.language or lang, "voice")
        speech = rt.tts.synthesize(speakable(response["answer"]), response["language"])
        return {"transcript": transcript.to_dict(), "response": response, "speech": speech.to_dict()}

    @app.post("/vision")
    async def vision(image: UploadFile = File(...), text: str = Form(""), language: str = Form("auto"),
                     auth: AuthContext = Depends(current_user)):
        lang = lang_of(language)
        data = await read_upload(image)
        question = text.strip() or "What is wrong with my crop? [photo]"
        return answer(question, auth, lang, "photo", image=data)

    @app.get("/escalations")
    def escalations(status: str | None = "open", auth: AuthContext = Depends(current_user)):
        try:
            return {"escalations": list_escalations(get_runtime().engine, auth, status or None)}
        except PermissionError as exc:
            raise HTTPException(403, str(exc))

    @app.post("/escalations/{escalation_id}/resolve")
    def resolve(escalation_id: str, req: ResolveRequest, auth: AuthContext = Depends(current_user)):
        try:
            return resolve_escalation(get_runtime().engine, auth, escalation_id, req.resolution)
        except PermissionError as exc:
            raise HTTPException(403, str(exc))
        except KeyError:
            raise HTTPException(404, "no such escalation")

    if FRONTEND_DIR.is_dir():
        app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
    return app


app = create_app()
