"""
Phase 3: the four FastAPI services, in-process with TestClient (no Docker, no network).

Also checks that the gateway's HTTP clients (HttpBackend, RemoteVision, RemoteSTT, RemoteTTS)
speak exactly the protocol the services implement, by pointing them at the TestClients.
"""

from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient

from src import data_hygiene as dh
from src.retrieval import DocumentRetriever, HttpBackend
from src.services_clients import RemoteSTT, RemoteTTS, RemoteVision
from src.voice import MockSTT, TextOnlyTTS

QT = dh.DATA_PACK / "images" / "quality_tests"
RUST = dh.REPO_ROOT / "data" / "public_plant_images" / "plantdoc_soybean_07feb_ma_sbr3.JPG.jpg"


@pytest.fixture(scope="module")
def gateway(runtime):
    from services.gateway.app import create_app

    return TestClient(create_app(runtime))


def H(user, role=None, district=None):
    h = {"X-User-Id": user}
    if role:
        h["X-User-Role"] = role
    if district:
        h["X-User-District"] = district
    return h


# ---------------------------------------------------------------------------
# gateway
# ---------------------------------------------------------------------------

def test_health_reports_models_without_secrets(gateway, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-value")
    r = gateway.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["service"] == "gateway"
    assert body["models"]["embedding"]["model"] and "stt" in body["models"]
    assert body["backends"]["database"] == "sqlite"
    assert "super-secret-value" not in r.text


def test_identity_headers_are_verified(gateway):
    assert gateway.get("/me").status_code == 401
    assert gateway.get("/me", headers=H("F9999")).status_code == 401
    assert gateway.get("/me", headers=H("F0001", "expert")).status_code == 403          # cannot claim a role
    assert gateway.get("/me", headers=H("S001", "field_officer", "Nashik")).status_code == 403
    me = gateway.get("/me", headers=H("S001", "field_officer", "Indore")).json()
    assert me["role"] == "field_officer" and me["district"] == "Indore"
    expert = gateway.get("/me", headers=H("S103", "expert")).json()
    assert expert["domains"] == ["finance", "schemes"]


def test_chat_answers_with_sources(gateway):
    r = gateway.post("/chat", json={"text": "इंदौर मंडी में सोयाबीन का भाव क्या है?", "language": "auto"},
                     headers=H("F0001", "farmer"))
    assert r.status_code == 200
    body = r.json()
    assert body["language"] == "hi" and body["action"] == "answer"
    assert "₹4,850" in body["answer"]
    assert any(s["ref"] == "feeds/prices_latest.json" for s in body["sources"])


def test_chat_validation(gateway):
    assert gateway.post("/chat", json={"text": ""}, headers=H("F0001")).status_code == 422
    assert gateway.post("/chat", json={"text": "hi", "language": "fr"}, headers=H("F0001")).status_code == 422


def test_chat_rbac_refusal_over_http(gateway):
    body = gateway.post("/chat", json={"text": "Show loan of F0002"}, headers=H("F0001")).json()
    assert body["action"] == "refuse" and "₹" not in body["answer"]


def test_vision_endpoint_quality_gate_and_escalation(gateway):
    bad = gateway.post("/vision", headers=H("F0035"), data={"text": "What is this disease?", "language": "en"},
                       files={"image": ("blurry.jpg", (QT / "leaf_blurry.jpg").read_bytes(), "image/jpeg")})
    assert bad.status_code == 200 and bad.json()["action"] == "ask_retake"

    rust = gateway.post("/vision", headers=H("F0001"), data={"text": "ये क्या बीमारी है?"},
                        files={"image": ("leaf.jpg", RUST.read_bytes(), "image/jpeg")})
    body = rust.json()
    assert body["action"] == "escalate" and body["escalation"]["domain"] == "crop_health"

    junk = gateway.post("/vision", headers=H("F0001"), files={"image": ("x.jpg", b"not an image", "image/jpeg")})
    assert junk.status_code == 422


def test_voice_endpoint_offline_mock(gateway):
    r = gateway.post("/voice", headers=H("F0012"),
                     data={"language": "auto", "hint": "लासलगाव बाजारात कांद्याचा भाव काय आहे?"},
                     files={"audio": ("q.webm", b"\x1aE\xdf\xa3fake", "audio/webm")})
    assert r.status_code == 200
    body = r.json()
    assert body["transcript"]["mode"] == "mock" and body["transcript"]["language"] == "mr"
    assert body["response"]["language"] == "mr" and "₹2,170" in body["response"]["answer"]
    assert body["speech"]["mode"] == "text_only" and body["speech"]["audio_base64"] is None

    silent = gateway.post("/voice", headers=H("F0012"), files={"audio": ("q.webm", b"x", "audio/webm")}).json()
    assert silent["response"] is None and silent["transcript"]["error"]


def test_escalation_queue_over_http(gateway):
    created = gateway.post("/chat", json={"text": "Can I spray Paracloride 24 SL on cotton?"},
                           headers=H("F0024")).json()
    assert created["action"] == "block_and_escalate"
    eid = created["escalation"]["escalation_id"]

    def queue(user, role=None):
        return gateway.get("/escalations", headers=H(user, role))

    assert eid in {e["escalation_id"] for e in queue("F0024").json()["escalations"]}
    assert eid in {e["escalation_id"] for e in queue("S101", "expert").json()["escalations"]}
    assert eid not in {e["escalation_id"] for e in queue("S103", "expert").json()["escalations"]}
    assert eid not in {e["escalation_id"] for e in queue("F0001").json()["escalations"]}
    assert queue("S900").status_code == 403

    resolve = f"/escalations/{eid}/resolve"
    assert gateway.post(resolve, json={"resolution": "x"}, headers=H("F0024")).status_code == 403
    assert gateway.post(resolve, json={"resolution": "x"}, headers=H("S103")).status_code == 403
    assert gateway.post("/escalations/NOPE/resolve", json={"resolution": "x"}, headers=H("S101")).status_code == 404
    ok = gateway.post(resolve, json={"resolution": "Not for farmers; licensed applicator only."},
                      headers=H("S101", "expert"))
    assert ok.status_code == 200 and ok.json()["status"] == "resolved"
    done = gateway.get("/escalations?status=resolved", headers=H("F0024")).json()["escalations"]
    assert any(e["escalation_id"] == eid and e["resolution"] for e in done)


def test_frontend_is_served(gateway):
    r = gateway.get("/")
    assert r.status_code == 200 and "KisanVaani" in r.text
    for asset in ("app.js", "styles.css"):
        assert gateway.get(f"/{asset}").status_code == 200
    html = r.text
    for needed in ('id="language"', 'data-role="field_officer"', 'data-role="expert"', 'id="mic"',
                   'id="photo"', 'id="queue-list"', 'id="district"'):
        assert needed in html
    for code in ("en", "hi", "hi-en", "mr", "te", "ta"):
        assert f'value="{code}"' in html


# ---------------------------------------------------------------------------
# rag-service, vision-service, voice-service + their clients
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def rag(knowledge_store):
    from services.rag_service.app import create_app

    return TestClient(create_app(knowledge_store))


def test_rag_service_health_and_search(rag):
    h = rag.get("/health").json()
    assert h["status"] == "ok" and h["points"] > 0 and h["embedder"]
    hits = rag.post("/search", json={"query": "drip subsidy percent", "top_k": 3}).json()["hits"]
    assert hits and {"doc_id", "text", "is_current", "score"} <= set(hits[0])
    assert rag.get("/documents/NOPE/chunks").status_code == 404
    assert rag.post("/search", json={"query": ""}).status_code == 422


def test_http_backend_matches_local_backend(rag, retriever):
    remote = DocumentRetriever(HttpBackend("http://testserver", client=rag))
    for doc_id in ("KB-CROP-SOY-HI", "KB-COOP-SAFE-EN", "KB-SCH-DRIP-2026"):
        assert remote.full_text(doc_id) == retriever.full_text(doc_id) != ""
    local = [h.doc_id for h in retriever.backend.search("pink bollworm pheromone trap", top_k=3)]
    assert [h.doc_id for h in remote.search("pink bollworm pheromone trap", top_k=3)] == local


def test_vision_service_and_remote_client():
    from services.vision_service.app import create_app
    from src.vision import HeuristicLeafClassifier, VisionService

    client = TestClient(create_app(VisionService(HeuristicLeafClassifier())))
    assert client.get("/health").json()["classifier"] == "HeuristicLeafClassifier"
    remote = RemoteVision("http://testserver", client=client)
    dark = remote.analyze((QT / "leaf_too_dark.jpg").read_bytes())
    assert dark.quality.status == "too_dark" and dark.prediction is None
    rust = remote.analyze(RUST.read_bytes(), "soybean")
    assert rust.prediction.condition == "rust" and rust.prediction.confidence < rust.min_confidence
    assert client.post("/analyze", files={"image": ("x", b"junk", "image/jpeg")}).status_code == 422


def test_voice_service_and_remote_clients():
    from services.voice_service.app import create_app

    client = TestClient(create_app(MockSTT(), TextOnlyTTS()))
    h = client.get("/health").json()
    assert h["stt"] == "mock" and h["tts"] == "text_only"
    t = RemoteSTT("http://testserver", client=client).transcribe(
        b"x", "a.webm", None, "Indore mandi mein soybean ka bhav kya hai?")
    assert t.language == "hi-en" and t.mode == "mock"
    s = RemoteTTS("http://testserver", client=client).synthesize("namaste", "hi")
    assert s.audio_base64 is None and s.mode == "text_only"


def test_voice_service_returns_sarvam_audio_when_configured():
    from services.voice_service.app import create_app

    class FakeTTS:
        mode = "sarvam:bulbul:v3"

        def synthesize(self, text, language):
            from src.voice import Speech
            return Speech(base64.b64encode(b"RIFF").decode(), "audio/wav", self.mode)

    client = TestClient(create_app(MockSTT(), FakeTTS()))
    body = client.post("/tts", json={"text": "नमस्ते", "language": "hi"}).json()
    assert base64.b64decode(body["audio_base64"]) == b"RIFF" and body["mime"] == "audio/wav"
