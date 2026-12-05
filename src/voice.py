"""
voice.py — speech in and out for en, hi, hi-en, mr, te, ta.

STT  SarvamSTT   POST {SARVAM_BASE_URL}/speech-to-text   (multipart: file, model=saaras:v3,
                 language_code=hi-IN|...|unknown)  -> {"transcript", "language_code"}
     MockSTT     offline/CI: returns the typed hint (the UI always offers a text box), so the
                 voice endpoint is testable without audio models or network.
TTS  SarvamTTS   POST {SARVAM_BASE_URL}/text-to-speech   (json: text, target_language_code,
                 model=bulbul:v3[, speaker]) -> {"audios": [base64 wav]}
     TextOnlyTTS offline/CI: no audio; the UI shows the text answer instead.

Code-mixed Hinglish is sent as hi-IN (saaras handles code-switching). The language the farmer
actually spoke is re-derived from the transcript with i18n.detect_language, so a Hinglish
transcript in Latin script is answered in Hinglish, not in Devanagari Hindi.
All network errors degrade to the fallback; a farmer never gets a stack trace.
"""

from __future__ import annotations

import base64
import logging
from dataclasses import asdict, dataclass

from src import models_config as mc
from src.i18n import detect_language

log = logging.getLogger("kisanvaani.voice")
_SARVAM_TO_LANG = {v: k for k, v in mc.SARVAM_LANGUAGE_CODES.items() if k != "hi-en"}


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str | None        # our code: en, hi, hi-en, mr, te, ta
    mode: str                    # sarvam:<model> | mock
    error: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Speech:
    audio_base64: str | None
    mime: str | None
    mode: str                    # sarvam:<model> | text_only
    error: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _language_from(text: str, sarvam_code: str | None, requested: str | None) -> str:
    detected = detect_language(text) if text else None
    if detected == "hi-en" or (requested == "hi-en" and detected in ("hi-en", "en")):
        return "hi-en"
    if sarvam_code in _SARVAM_TO_LANG:
        return _SARVAM_TO_LANG[sarvam_code]
    return detected or requested or "en"


class MockSTT:
    mode = "mock"

    def transcribe(self, audio: bytes, filename: str = "audio.wav", language: str | None = None,
                   hint: str | None = None) -> Transcript:
        text = (hint or "").strip()
        lang = _language_from(text, None, language) if text else (language or None)
        return Transcript(text, lang, self.mode,
                          None if text else "speech recognition is offline: please type your question")


class SarvamSTT:
    def __init__(self, client=None):
        import httpx

        self.client = client or httpx.Client(timeout=mc.http_timeout())
        self.model = mc.sarvam_stt_model()
        self.mode = f"sarvam:{self.model}"

    def transcribe(self, audio: bytes, filename: str = "audio.wav", language: str | None = None,
                   hint: str | None = None) -> Transcript:
        data = {"model": self.model,
                "language_code": mc.SARVAM_LANGUAGE_CODES.get(language or "", "unknown")}
        if mc.sarvam_stt_mode():
            data["mode"] = mc.sarvam_stt_mode()
        mime = "audio/webm" if filename.endswith(".webm") else "audio/wav"
        try:
            r = self.client.post(f"{mc.sarvam_base_url()}/speech-to-text",
                                 headers={"api-subscription-key": mc.sarvam_api_key()},
                                 files={"file": (filename, audio, mime)}, data=data)
            r.raise_for_status()
            body = r.json()
            text = (body.get("transcript") or "").strip()
            return Transcript(text, _language_from(text, body.get("language_code"), language), self.mode)
        except Exception as exc:                            # network, 4xx/5xx, bad JSON
            log.warning("Sarvam STT failed (%s); falling back to typed hint", type(exc).__name__)
            fallback = MockSTT().transcribe(audio, filename, language, hint)
            return Transcript(fallback.text, fallback.language, "mock", f"sarvam_error:{type(exc).__name__}")


class TextOnlyTTS:
    mode = "text_only"

    def synthesize(self, text: str, language: str) -> Speech:
        return Speech(None, None, self.mode)


class SarvamTTS:
    def __init__(self, client=None):
        import httpx

        self.client = client or httpx.Client(timeout=mc.http_timeout())
        self.model = mc.sarvam_tts_model()
        self.mode = f"sarvam:{self.model}"

    def synthesize(self, text: str, language: str) -> Speech:
        payload = {"text": text[:mc.sarvam_tts_max_chars()], "model": self.model,
                   "target_language_code": mc.SARVAM_LANGUAGE_CODES.get(language, "en-IN")}
        if mc.sarvam_tts_speaker():
            payload["speaker"] = mc.sarvam_tts_speaker()
        try:
            r = self.client.post(f"{mc.sarvam_base_url()}/text-to-speech",
                                 headers={"api-subscription-key": mc.sarvam_api_key()}, json=payload)
            r.raise_for_status()
            audios = r.json().get("audios") or []
            if not audios:
                raise ValueError("no audio in response")
            base64.b64decode(audios[0], validate=True)       # fail here, not in the browser
            return Speech(audios[0], "audio/wav", self.mode)
        except Exception as exc:
            log.warning("Sarvam TTS failed (%s); answering with text only", type(exc).__name__)
            return Speech(None, None, "text_only", f"sarvam_error:{type(exc).__name__}")


def get_stt(client=None):
    return SarvamSTT(client) if mc.speech_enabled() else MockSTT()


def get_tts(client=None):
    return SarvamTTS(client) if mc.speech_enabled() else TextOnlyTTS()


def speakable(answer: str) -> str:
    """Drop quoted guide text and bracketed English glosses before speaking (shorter audio)."""
    import re

    text = re.sub(r"\s*\([A-Za-z_ ]+\)", "", answer)
    return re.sub(r"\s+", " ", text).strip()
