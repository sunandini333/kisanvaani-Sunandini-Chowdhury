"""
Phase 3: voice, vision, embeddings and LLM layers, including their offline fallbacks.

No test makes a network call: Sarvam / Gemini / Groq are exercised through httpx.MockTransport,
and the EfficientNet wrapper through a fake ONNX session (no multi-GB weights in CI).
"""

from __future__ import annotations

import base64
import re
import json

import httpx
import numpy as np
import pytest

from src import data_hygiene as dh
from src import models_config as mc
from src.knowledge_store import HASH_EMBEDDER_NAME, HashingEmbedder, get_embedder
from src.llm import LLMRouter, check_rewrite, numbers_in
from src.vision import (EfficientNetB0Classifier, HeuristicLeafClassifier, PLANTVILLAGE_LABELS, VisionService,
                        check_quality, decode_image, get_classifier, label_to_condition)
from src.voice import MockSTT, SarvamSTT, SarvamTTS, TextOnlyTTS, get_stt, get_tts, speakable

QT = dh.DATA_PACK / "images" / "quality_tests"
RUST_PHOTO = dh.REPO_ROOT / "data" / "public_plant_images" / "plantdoc_soybean_07feb_ma_sbr3.JPG.jpg"
HEALTHY_PHOTOS = sorted((dh.REPO_ROOT / "data" / "public_plant_images").glob("plantdoc_soybean_*"))


def _clear_keys(monkeypatch):
    for k in ("SARVAM_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "LLM_PROVIDER", "EMBED_BACKEND",
              "KISANVAANI_OFFLINE", "CI"):
        monkeypatch.delenv(k, raising=False)


# ---------------------------------------------------------------------------
# Vision: OpenCV quality gate on the three quality_tests images
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name,expected", [("leaf_blurry.jpg", "too_blurry"),
                                           ("leaf_too_dark.jpg", "too_dark"),
                                           ("leaf_clear_synthetic.jpg", "ok")])
def test_quality_gate_on_the_three_test_images(name, expected):
    quality = check_quality(decode_image((QT / name).read_bytes()))
    assert quality.status == expected


@pytest.mark.parametrize("name", ["leaf_blurry.jpg", "leaf_too_dark.jpg", "leaf_clear_synthetic.jpg"])
def test_in_memory_gate_matches_phase1_file_gate(name):
    """Same thresholds as data_hygiene.check_image_quality (the Phase-1 audit)."""
    assert check_quality(decode_image((QT / name).read_bytes())).status == dh.check_image_quality(QT / name).status


def test_bad_photo_is_never_classified():
    result = VisionService(HeuristicLeafClassifier()).analyze_path(QT / "leaf_blurry.jpg")
    assert result.quality.status == "too_blurry" and result.prediction is None


def test_unreadable_bytes_raise_value_error():
    with pytest.raises(ValueError):
        decode_image(b"not an image")


def test_heuristic_finds_rust_pustules_but_stays_below_threshold():
    result = VisionService(HeuristicLeafClassifier()).analyze(RUST_PHOTO.read_bytes(), "soybean")
    assert result.quality.status == "ok"
    p = result.prediction
    assert p.condition == "rust" and p.crop == "soybean"
    # A heuristic must never be confident enough to trigger spray advice on its own.
    assert p.confidence < result.min_confidence == mc.vision_min_confidence()


@pytest.mark.parametrize("photo", [p for p in HEALTHY_PHOTOS if "sbr" not in p.name])
def test_heuristic_does_not_call_healthy_soybean_leaves_rust(photo):
    result = VisionService(HeuristicLeafClassifier()).analyze(photo.read_bytes(), "soybean")
    if result.prediction is not None:
        assert result.prediction.condition != "rust"


def test_classifier_falls_back_to_heuristic_without_weights(monkeypatch, tmp_path):
    monkeypatch.setenv("VISION_MODEL_PATH", str(tmp_path / "missing.onnx"))
    assert isinstance(get_classifier(), HeuristicLeafClassifier)


def test_classifier_uses_heuristic_in_ci_even_with_weights(monkeypatch, tmp_path):
    weights = tmp_path / "model.onnx"
    weights.write_bytes(b"x")
    monkeypatch.setenv("VISION_MODEL_PATH", str(weights))
    monkeypatch.setenv("CI", "true")
    assert isinstance(get_classifier(), HeuristicLeafClassifier)


def test_corrupt_weights_fall_back_instead_of_crashing(monkeypatch, tmp_path):
    weights = tmp_path / "model.onnx"
    weights.write_bytes(b"not an onnx model")
    monkeypatch.setenv("VISION_MODEL_PATH", str(weights))
    monkeypatch.delenv("CI", raising=False)
    assert isinstance(get_classifier(), HeuristicLeafClassifier)


@pytest.mark.parametrize("label,crop,condition", [
    ("Soybean___healthy", "soybean", "healthy"),
    ("Corn_(maize)___Common_rust_", None, "rust"),
    ("Tomato___Tomato_mosaic_virus", None, "yellow mosaic"),
    ("Potato___Late_blight", None, "blight"),
    ("Pepper,_bell___Bacterial_spot", "chilli", "leaf spot"),
])
def test_plantvillage_labels_map_to_conditions(label, crop, condition):
    assert label in PLANTVILLAGE_LABELS
    assert label_to_condition(label) == (crop, condition)


class _FakeSession:
    """Stands in for onnxruntime.InferenceSession: checks the input tensor, returns fixed logits."""

    def __init__(self, hot: int, n: int):
        self.hot, self.n, self.seen = hot, n, None

    def run(self, _outputs, feeds):
        (x,) = feeds.values()
        self.seen = x
        logits = np.zeros((1, self.n), dtype=np.float32)
        logits[0, self.hot] = 8.0
        return [logits]


def test_efficientnet_wrapper_preprocessing_and_softmax():
    clf = object.__new__(EfficientNetB0Classifier)          # no weights needed
    hot = PLANTVILLAGE_LABELS.index("Soybean___healthy")
    clf.session, clf.input_name, clf.labels = _FakeSession(hot, len(PLANTVILLAGE_LABELS)), "input", PLANTVILLAGE_LABELS
    image = decode_image((QT / "leaf_clear_synthetic.jpg").read_bytes())
    p = clf.predict(image, "soybean")
    x = clf.session.seen
    assert x.shape == (1, 3, 224, 224) and x.dtype == np.float32      # NCHW, ImageNet-normalised
    assert -3 < float(x.min()) and float(x.max()) < 3
    assert p.label == "Soybean___healthy" and p.condition == "healthy" and p.crop == "soybean"
    assert p.confidence > 0.95 and p.model == "efficientnet_b0_onnx"
    assert p.details["top3"][0][0] == "Soybean___healthy"


# ---------------------------------------------------------------------------
# Voice: Sarvam saaras:v3 / bulbul:v3 with offline fallbacks
# ---------------------------------------------------------------------------

def test_offline_voice_uses_mock_and_text_only(monkeypatch):
    _clear_keys(monkeypatch)
    monkeypatch.setenv("SARVAM_API_KEY", "sk-test")
    monkeypatch.setenv("CI", "true")                          # CI wins over a key: no network
    assert isinstance(get_stt(), MockSTT) and isinstance(get_tts(), TextOnlyTTS)


def test_no_key_means_mock(monkeypatch):
    _clear_keys(monkeypatch)
    assert isinstance(get_stt(), MockSTT) and isinstance(get_tts(), TextOnlyTTS)


def test_mock_stt_uses_typed_hint_and_detects_language():
    t = MockSTT().transcribe(b"\x00" * 10, hint="सोयाबीन का भाव क्या है?")
    assert t.text.startswith("सोयाबीन") and t.language == "hi" and t.mode == "mock"
    empty = MockSTT().transcribe(b"\x00" * 10)
    assert empty.text == "" and empty.error


def test_sarvam_stt_request_and_language_mapping(monkeypatch):
    _clear_keys(monkeypatch)
    monkeypatch.setenv("SARVAM_API_KEY", "sk-test")
    seen = {}

    def handler(request: httpx.Request):
        seen["url"], seen["key"] = str(request.url), request.headers.get("api-subscription-key")
        seen["body"] = request.content
        return httpx.Response(200, json={"transcript": "कांद्याचा भाव काय आहे?", "language_code": "mr-IN"})

    stt = SarvamSTT(httpx.Client(transport=httpx.MockTransport(handler)))
    assert isinstance(get_stt(), SarvamSTT)
    t = stt.transcribe(b"RIFF....", "q.wav", "mr")
    assert seen["url"].endswith("/speech-to-text") and seen["key"] == "sk-test"
    assert b"saaras:v3" in seen["body"] and b"mr-IN" in seen["body"]
    assert t.text == "कांद्याचा भाव काय आहे?" and t.language == "mr" and t.mode == "sarvam:saaras:v3"


def test_sarvam_stt_failure_falls_back_to_hint(monkeypatch):
    _clear_keys(monkeypatch)
    monkeypatch.setenv("SARVAM_API_KEY", "sk-test")
    stt = SarvamSTT(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    t = stt.transcribe(b"x", hint="onion price Lasalgaon")
    assert t.text == "onion price Lasalgaon" and t.mode == "mock" and t.error.startswith("sarvam_error")


def test_sarvam_tts_request_and_audio(monkeypatch):
    _clear_keys(monkeypatch)
    monkeypatch.setenv("SARVAM_API_KEY", "sk-test")
    audio = base64.b64encode(b"RIFFfakewav").decode()
    seen = {}

    def handler(request: httpx.Request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"audios": [audio]})

    s = SarvamTTS(httpx.Client(transport=httpx.MockTransport(handler))).synthesize("नमस्ते", "hi-en")
    assert seen["model"] == "bulbul:v3" and seen["target_language_code"] == "hi-IN"
    assert s.audio_base64 == audio and s.mime == "audio/wav" and s.error is None


def test_sarvam_tts_bad_response_degrades_to_text(monkeypatch):
    _clear_keys(monkeypatch)
    monkeypatch.setenv("SARVAM_API_KEY", "sk-test")
    s = SarvamTTS(httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"audios": []})))).synthesize("hi", "en")
    assert s.audio_base64 is None and s.mode == "text_only"


def test_speakable_drops_english_glosses():
    assert speakable("यह प्रतिबंधित (banned) है।") == "यह प्रतिबंधित है।"


# ---------------------------------------------------------------------------
# Embeddings: bge-m3 configured, hashing fallback in CI
# ---------------------------------------------------------------------------

def test_bge_m3_is_the_configured_embedding_model(monkeypatch):
    monkeypatch.delenv("EMBED_MODEL", raising=False)
    assert mc.embed_model() == "BAAI/bge-m3"


def test_ci_uses_hashing_embedder_without_download(monkeypatch):
    _clear_keys(monkeypatch)
    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv("EMBED_DOWNLOAD", "true")
    assert mc.embed_allow_download() is False
    assert get_embedder().name == HASH_EMBEDDER_NAME


def test_hashing_embedder_is_deterministic_and_normalised():
    e = HashingEmbedder()
    a, b, c, d = (np.asarray(v) for v in e.embed_queries(
        ["सोयाबीन पीला मोज़ेक", "सोयाबीन पीला मोज़ेक", "सोयाबीन में पीला मोज़ेक रोग", "KCC loan interest rate"]))
    assert list(a) == list(b) and len(a) == 768
    assert abs(float(np.linalg.norm(a)) - 1.0) < 1e-5
    near, far = float(np.dot(a, c)), float(np.dot(a, d))
    assert near > far


# ---------------------------------------------------------------------------
# LLM: Gemini / Groq tool calling, template fallback, rewrite guard
# ---------------------------------------------------------------------------

def test_llm_provider_selection(monkeypatch):
    _clear_keys(monkeypatch)
    assert mc.llm_provider() == "template"
    monkeypatch.setenv("GROQ_API_KEY", "g")
    assert mc.llm_provider() == "groq"
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    assert mc.llm_provider() == "gemini"
    monkeypatch.setenv("CI", "true")
    assert mc.llm_provider() == "template"


def test_template_provider_makes_no_calls():
    def boom(_):
        raise AssertionError("network call in template mode")

    r = LLMRouter("template", httpx.Client(transport=httpx.MockTransport(boom)))
    assert r.classify("anything") is None
    assert r.polish("₹2,170 on 2026-12-01", "en").text == "₹2,170 on 2026-12-01"


def test_gemini_tool_call_classify_and_polish(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    calls = []

    def handler(request: httpx.Request):
        body = json.loads(request.content)
        calls.append(body)
        name = body["tools"][0]["functionDeclarations"][0]["name"]
        args = {"domains": ["market"]} if name == "route_query" else \
            {"answer": "Onion at Lasalgaon on 2026-12-01: ₹2,170 per quintal."}
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"functionCall": {"name": name, "args": args}}]}}]})

    r = LLMRouter("gemini", httpx.Client(transport=httpx.MockTransport(handler)))
    assert r.classify("kanda rate?") == ["market"]
    out = r.polish("Lasalgaon onion price on 2026-12-01: ₹2,170 per quintal.", "en")
    assert out.used_llm and out.provider == "gemini:gemini-2.5-flash"
    assert calls[0]["toolConfig"]["functionCallingConfig"]["mode"] == "ANY"


def test_groq_rewrite_that_changes_a_number_is_rejected(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "g")

    def handler(request: httpx.Request):
        body = json.loads(request.content)
        assert body["model"] == "llama-3.3-70b-versatile"
        args = json.dumps({"answer": "Onion is ₹2,500 per quintal."})
        return httpx.Response(200, json={"choices": [{"message": {"tool_calls": [
            {"function": {"name": "final_answer", "arguments": args}}]}}]})

    draft = "Onion is ₹2,170 per quintal."
    out = LLMRouter("groq", httpx.Client(transport=httpx.MockTransport(handler))).polish(draft, "en")
    assert out.text == draft and not out.used_llm and "numbers changed" in out.note


def test_llm_error_falls_back_to_template():
    r = LLMRouter("gemini", httpx.Client(transport=httpx.MockTransport(lambda q: httpx.Response(503))))
    out = r.polish("Draft ₹100.", "en")
    assert out.text == "Draft ₹100." and out.note.startswith("llm_error")


@pytest.mark.parametrize("rewrite,reason", [
    ("Price will surely rise, sell later. ₹2,170 L0014 O90001", "price promise"),
    ("₹2,170 for L0014", "ids dropped"),
    ("", "empty"),
])
def test_rewrite_guard(rewrite, reason):
    draft = "₹2,170 for L0014 and O90001"
    assert reason in check_rewrite(draft, rewrite)


def test_numbers_in_normalises_indian_grouping():
    assert numbers_in("₹1,35,000 and 45%") == {"135000", "45"}


# ---------------------------------------------------------------------------
# Configuration: .env loading never overrides the environment and is off in CI
# ---------------------------------------------------------------------------

def test_dotenv_loader(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text("# comment\nKV_TEST_A=from_file\nKV_TEST_B=from_file\nKV_TEST_EMPTY=\n"
                   'export KV_TEST_Q="quoted"\n', encoding="utf-8")
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv("KV_TEST_B", "from_env")
    for k in ("KV_TEST_A", "KV_TEST_EMPTY", "KV_TEST_Q"):
        monkeypatch.delenv(k, raising=False)
    assert mc.load_dotenv(env) == 3
    import os
    assert os.environ["KV_TEST_A"] == "from_file" and os.environ["KV_TEST_B"] == "from_env"
    assert os.environ["KV_TEST_Q"] == "quoted"
    assert mc._env("KV_TEST_EMPTY", "default") == "default"          # empty value = default
    for k in ("KV_TEST_A", "KV_TEST_EMPTY", "KV_TEST_Q"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CI", "true")
    assert mc.load_dotenv(env) == 0


def test_env_example_lists_every_key_and_no_secret():
    text = (dh.REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    for key in ("SARVAM_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "SARVAM_STT_MODEL", "SARVAM_TTS_MODEL",
                "EMBED_MODEL", "GEMINI_MODEL", "GROQ_MODEL", "LLM_PROVIDER", "VISION_MODEL_PATH"):
        assert re.search(rf"^{key}=", text, re.M), key
    for key in ("SARVAM_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY"):
        assert re.search(rf"^{key}=\s*$", text, re.M), f"{key} must be empty in the example"
    ignored = (dh.REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in ignored
