"""
voice-service — speech in, speech out. FastAPI, port 8003 (internal).

    POST /stt    multipart audio (+ language, hint)  -> Transcript  (Sarvam saaras:v3 | mock)
    POST /tts    {"text", "language"}                 -> Speech      (Sarvam bulbul:v3 | text_only)
    GET  /health

Without SARVAM_API_KEY (or with CI=true / KISANVAANI_OFFLINE=1) no network call is made: STT
returns the typed hint (the web app sends what the user typed alongside the recording) and TTS
returns no audio, so the client simply shows the text.
"""

from __future__ import annotations

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from src import models_config as mc
from src.voice import get_stt, get_tts

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


class TTSRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    language: str = "en"


def create_app(stt=None, tts=None) -> FastAPI:
    mc.load_dotenv()
    app = FastAPI(title="KisanVaani voice-service", version="3.0")
    stt = stt or get_stt()
    tts = tts or get_tts()

    @app.get("/health")
    def health():
        return {"status": "ok", "service": "voice", "stt": getattr(stt, "mode", type(stt).__name__),
                "tts": getattr(tts, "mode", type(tts).__name__), "speech_enabled": mc.speech_enabled()}

    @app.post("/stt")
    async def speech_to_text(audio: UploadFile = File(...), language: str = Form("auto"), hint: str = Form("")):
        data = await audio.read()
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "audio larger than 10 MB")
        lang = None if language in ("", "auto") else language
        return stt.transcribe(data, audio.filename or "audio.webm", lang, hint or None).to_dict()

    @app.post("/tts")
    def text_to_speech(req: TTSRequest):
        return tts.synthesize(req.text, req.language).to_dict()

    return app


app = create_app()
