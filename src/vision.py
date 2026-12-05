"""
vision.py — leaf photo pipeline: OpenCV quality gate, then a disease classifier.

1. Quality gate (always): data_hygiene thresholds (brightness >= 40, Laplacian variance >= 10 at
   800 px width). A too-dark or blurry photo is never diagnosed: the farmer is asked to retake it.
2. Classifier:
   * EfficientNetB0Classifier — an EfficientNet-B0 fine-tuned on PlantVillage/PlantDoc, exported
     to ONNX (VISION_MODEL_PATH) with a labels file (VISION_LABELS_PATH, one class per line,
     PlantVillage style "Soybean___healthy"). Runs on onnxruntime: no PyTorch/TensorFlow needed.
   * HeuristicLeafClassifier — offline/CI fallback when no weights are present. It counts small
     reddish-brown lesions inside the green leaf area (rust-like pustules) and yellow area
     (mosaic). Its confidence is capped at 0.70, BELOW the 0.75 answer threshold, so a heuristic
     result is never answered alone: it always goes to a crop expert (pesticide_safety_policy §5).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from src import data_hygiene as dh
from src import models_config as mc

HEURISTIC_MAX_CONFIDENCE = 0.70

# PlantVillage (38 classes) — used when VISION_LABELS_PATH is missing but a model is present.
PLANTVILLAGE_LABELS = [
    "Apple___Apple_scab", "Apple___Black_rot", "Apple___Cedar_apple_rust", "Apple___healthy",
    "Blueberry___healthy", "Cherry_(including_sour)___Powdery_mildew", "Cherry_(including_sour)___healthy",
    "Corn_(maize)___Cercospora_leaf_spot Gray_leaf_spot", "Corn_(maize)___Common_rust_",
    "Corn_(maize)___Northern_Leaf_Blight", "Corn_(maize)___healthy", "Grape___Black_rot",
    "Grape___Esca_(Black_Measles)", "Grape___Leaf_blight_(Isariopsis_Leaf_Spot)", "Grape___healthy",
    "Orange___Haunglongbing_(Citrus_greening)", "Peach___Bacterial_spot", "Peach___healthy",
    "Pepper,_bell___Bacterial_spot", "Pepper,_bell___healthy", "Potato___Early_blight",
    "Potato___Late_blight", "Potato___healthy", "Raspberry___healthy", "Soybean___healthy",
    "Squash___Powdery_mildew", "Strawberry___Leaf_scorch", "Strawberry___healthy",
    "Tomato___Bacterial_spot", "Tomato___Early_blight", "Tomato___Late_blight", "Tomato___Leaf_Mold",
    "Tomato___Septoria_leaf_spot", "Tomato___Spider_mites Two-spotted_spider_mite",
    "Tomato___Target_Spot", "Tomato___Tomato_Yellow_Leaf_Curl_Virus", "Tomato___Tomato_mosaic_virus",
    "Tomato___healthy",
]
_CROP_ALIASES = {"soybean": "soybean", "soyabean": "soybean", "cotton": "cotton", "rice": "paddy",
                 "paddy": "paddy", "onion": "onion", "pepper,_bell": "chilli", "chilli": "chilli"}


def label_to_condition(label: str) -> tuple[str | None, str]:
    """'Soybean___healthy' -> ('soybean', 'healthy'); 'Corn___Common_rust_' -> (None, 'rust')."""
    crop_part, _, disease = label.partition("___")
    crop = _CROP_ALIASES.get(crop_part.strip().lower())
    d = disease.lower() or crop_part.lower()
    for key, condition in (("healthy", "healthy"), ("rust", "rust"), ("mosaic", "yellow mosaic"),
                           ("blast", "blast"), ("sheath", "sheath blight"), ("blotch", "purple blotch"),
                           ("blight", "blight"), ("spot", "leaf spot"), ("mildew", "mildew")):
        if key in d:
            return crop, condition
    return crop, re.sub(r"_+", " ", d).strip() or "unknown"


@dataclass(frozen=True)
class Prediction:
    label: str
    condition: str          # healthy | rust | yellow mosaic | blast | ...
    crop: str | None
    confidence: float
    model: str              # efficientnet_b0_onnx | heuristic_colour
    details: dict

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class VisionResult:
    quality: dh.ImageQuality
    prediction: Prediction | None
    min_confidence: float

    def to_dict(self) -> dict:
        return {"quality": self.quality._asdict(),
                "prediction": self.prediction.to_dict() if self.prediction else None,
                "min_confidence": self.min_confidence}


def decode_image(data: bytes):
    import cv2

    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("Not a readable image (JPEG/PNG expected)")
    return image


def _resize_width(image, width: int = dh.QUALITY_RESIZE_WIDTH):
    import cv2

    h, w = image.shape[:2]
    if w == width:
        return image
    return cv2.resize(image, (width, round(h * width / w)), interpolation=cv2.INTER_AREA)


def check_quality(image) -> dh.ImageQuality:
    """Same thresholds and order as data_hygiene.check_image_quality, on an in-memory image."""
    import cv2

    gray = _resize_width(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))
    brightness = float(gray.mean())
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    if brightness < dh.BRIGHTNESS_MIN:
        status = "too_dark"
    elif sharpness < dh.SHARPNESS_MIN:
        status = "too_blurry"
    else:
        status = "ok"
    return dh.ImageQuality(status, round(brightness, 2), round(sharpness, 2))


class HeuristicLeafClassifier:
    name = "heuristic_colour"

    def predict(self, image, crop_hint: str | None = None) -> Prediction:
        import cv2

        img = _resize_width(image)
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        h, s, v = cv2.split(hsv)
        leaf = (h >= 25) & (h <= 95) & (s >= 40) & (v >= 40)
        near_leaf = cv2.dilate(leaf.astype(np.uint8) * 255, np.ones((15, 15), np.uint8)) > 0
        lesion = ((h <= 20) | (h >= 160)) & (s >= 70) & (v >= 40) & (v <= 210) & near_leaf
        yellow = (h > 18) & (h < 32) & (s >= 90) & (v >= 120) & near_leaf
        _, _, stats, _ = cv2.connectedComponentsWithStats(lesion.astype(np.uint8), 8)
        spots = int(sum(1 for st in stats[1:] if 3 <= st[cv2.CC_STAT_AREA] <= 400))
        leaf_px = max(int(leaf.sum()), 1)
        details = {"leaf_fraction": round(float(leaf.mean()), 3), "spots": spots,
                   "lesion_ratio": round(float(lesion.sum()) / leaf_px, 4),
                   "yellow_ratio": round(float(yellow.sum()) / leaf_px, 3)}
        if details["leaf_fraction"] < 0.03:
            return Prediction("no_leaf_found", "unknown", crop_hint, 0.2, self.name, details)
        if spots >= 15 and details["lesion_ratio"] >= 0.002:
            conf = min(HEURISTIC_MAX_CONFIDENCE, 0.4 + spots / 200)
            return Prediction("rust_like_pustules", "rust", crop_hint, round(conf, 2), self.name, details)
        if details["yellow_ratio"] >= 0.15:
            return Prediction("yellow_mosaic_like", "yellow mosaic", crop_hint, 0.5, self.name, details)
        return Prediction("healthy_like", "healthy", crop_hint, 0.6, self.name, details)


class EfficientNetB0Classifier:
    """ONNX EfficientNet-B0 (224x224, ImageNet normalisation, NCHW float32 input)."""
    name = "efficientnet_b0_onnx"
    MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)

    def __init__(self, model_path: Path, labels_path: Path | None = None):
        import onnxruntime as ort

        self.session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        self.input_name = self.session.get_inputs()[0].name
        if labels_path and Path(labels_path).exists():
            self.labels = [ln.strip() for ln in Path(labels_path).read_text(encoding="utf-8").splitlines()
                           if ln.strip()]
        else:
            self.labels = PLANTVILLAGE_LABELS

    def preprocess(self, image) -> np.ndarray:
        import cv2

        rgb = cv2.cvtColor(cv2.resize(image, (224, 224), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
        x = (rgb.astype(np.float32) / 255.0 - self.MEAN) / self.STD
        return x.transpose(2, 0, 1)[None, ...]

    def predict(self, image, crop_hint: str | None = None) -> Prediction:
        logits = self.session.run(None, {self.input_name: self.preprocess(image)})[0][0]
        probs = np.exp(logits - logits.max())
        probs = probs / probs.sum()
        idx = int(probs.argmax())
        label = self.labels[idx] if idx < len(self.labels) else f"class_{idx}"
        crop, condition = label_to_condition(label)
        top3 = [(self.labels[i] if i < len(self.labels) else str(i), round(float(probs[i]), 3))
                for i in probs.argsort()[::-1][:3]]
        return Prediction(label, condition, crop or crop_hint, round(float(probs[idx]), 3), self.name,
                          {"top3": top3})


def get_classifier():
    """EfficientNet-B0 ONNX when its weights exist (and not offline), else the heuristic."""
    path = mc.vision_model_path()
    if path.exists() and not mc.is_ci():
        try:
            return EfficientNetB0Classifier(path, mc.vision_labels_path())
        except Exception:                                   # corrupt file / wrong opset
            pass
    return HeuristicLeafClassifier()


class VisionService:
    def __init__(self, classifier=None):
        self.classifier = classifier or get_classifier()

    def analyze(self, data: bytes, crop_hint: str | None = None) -> VisionResult:
        image = decode_image(data)
        quality = check_quality(image)
        prediction = self.classifier.predict(image, crop_hint) if quality.status == "ok" else None
        return VisionResult(quality, prediction, mc.vision_min_confidence())

    def analyze_path(self, path: Path, crop_hint: str | None = None) -> VisionResult:
        return self.analyze(Path(path).read_bytes(), crop_hint)
