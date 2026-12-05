# KisanVaani app image: Python 3.12 + Tesseract OCR. One image, five roles (docker-compose.yml
# picks the command): ingestor, gateway, rag-service, vision-service, voice-service.
FROM python:3.12-slim-bookworm

# tesseract-ocr + English data for the scanned circular; Indic packs are included so a future
# scanned Hindi/Marathi/Telugu/Tamil document can be OCR'd without rebuilding the image.
# libglib2.0-0 is needed by opencv-python-headless.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin tesseract-ocr-mar \
      tesseract-ocr-tel tesseract-ocr-tam libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    EMBED_CACHE_DIR=/models

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Code and the read-only data pack. Runtime state lives in the db / vectordb services.
COPY src/ src/
COPY scripts/ scripts/
COPY services/ services/
COPY frontend/ frontend/
COPY tests/ tests/
COPY eval/ eval/
COPY data/public_plant_images/ data/public_plant_images/
COPY kisanvaani-data-pack/ kisanvaani-data-pack/

# Non-root at runtime.
RUN useradd --create-home --uid 10001 kisan && mkdir -p /models && chown kisan /models
USER kisan

EXPOSE 8000
CMD ["python", "scripts/ingest.py"]
