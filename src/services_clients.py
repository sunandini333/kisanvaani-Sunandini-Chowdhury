"""
services_clients.py — HTTP clients that let the gateway use vision-service and voice-service
with exactly the same interface as the in-process classes (VisionService, STT, TTS).
"""

from __future__ import annotations

import os

from src import data_hygiene as dh
from src import models_config as mc
from src.vision import Prediction, VisionResult, VisionService
from src.voice import Speech, Transcript, get_stt, get_tts


def _client(client=None):
    import httpx

    return client or httpx.Client(timeout=max(mc.http_timeout(), 30.0))


class RemoteVision:
    def __init__(self, base_url: str, client=None):
        self.base_url = base_url.rstrip("/")
        self.client = _client(client)

    def analyze(self, data: bytes, crop_hint: str | None = None) -> VisionResult:
        r = self.client.post(f"{self.base_url}/analyze", files={"image": ("leaf.jpg", data, "image/jpeg")},
                             data={"crop_hint": crop_hint or ""})
        r.raise_for_status()
        body = r.json()
        pred = body.get("prediction")
        return VisionResult(dh.ImageQuality(**body["quality"]), Prediction(**pred) if pred else None,
                            body["min_confidence"])


class RemoteSTT:
    def __init__(self, base_url: str, client=None):
        self.base_url = base_url.rstrip("/")
        self.client = _client(client)

    def transcribe(self, audio: bytes, filename: str = "audio.wav", language: str | None = None,
                   hint: str | None = None) -> Transcript:
        r = self.client.post(f"{self.base_url}/stt", files={"audio": (filename, audio, "application/octet-stream")},
                             data={"language": language or "auto", "hint": hint or ""})
        r.raise_for_status()
        return Transcript(**r.json())


class RemoteTTS:
    def __init__(self, base_url: str, client=None):
        self.base_url = base_url.rstrip("/")
        self.client = _client(client)

    def synthesize(self, text: str, language: str) -> Speech:
        r = self.client.post(f"{self.base_url}/tts", json={"text": text, "language": language})
        r.raise_for_status()
        return Speech(**r.json())


def remote_or_local_vision():
    url = os.getenv("VISION_SERVICE_URL")
    return RemoteVision(url) if url else VisionService()


def remote_or_local_speech():
    url = os.getenv("VOICE_SERVICE_URL")
    if url:
        return RemoteSTT(url), RemoteTTS(url)
    return get_stt(), get_tts()
