"""
vision-service — leaf photo quality gate + disease classifier. FastAPI, port 8002 (internal).

    POST /analyze   multipart image (+ crop_hint)  -> {"quality", "prediction", "min_confidence"}
    GET  /health

Quality gate: OpenCV blur (Laplacian variance), brightness and size, same thresholds as Phase 1.
Classifier: EfficientNet-B0 ONNX (PlantVillage/PlantDoc labels) when VISION_MODEL_PATH exists,
otherwise the deterministic colour heuristic (confidence capped below the 0.75 threshold, so a
heuristic answer always goes to an expert).
"""

from __future__ import annotations

from fastapi import FastAPI, File, Form, HTTPException, UploadFile

from src import models_config as mc
from src.vision import VisionService

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


def create_app(service: VisionService | None = None) -> FastAPI:
    mc.load_dotenv()
    app = FastAPI(title="KisanVaani vision-service", version="3.0")
    svc = service or VisionService()

    @app.get("/health")
    def health():
        return {"status": "ok", "service": "vision", "classifier": type(svc.classifier).__name__,
                "min_confidence": mc.vision_min_confidence()}

    @app.post("/analyze")
    async def analyze(image: UploadFile = File(...), crop_hint: str = Form("")):
        data = await image.read()
        if not data or len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(422, "image must be between 1 byte and 10 MB")
        try:
            return svc.analyze(data, crop_hint or None).to_dict()
        except ValueError as exc:                     # not decodable as an image
            raise HTTPException(422, str(exc))

    return app


app = create_app()
