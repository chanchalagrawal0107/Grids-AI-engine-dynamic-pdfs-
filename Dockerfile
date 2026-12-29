# Grids AI Engine: one image with the API, the job worker and the built web app.
# Not built on the development machine (no Docker there); see README §T.5.

FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
# ffmpeg renders videos; DejaVu fonts have the Arabic glyphs the video frames need.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
WORKDIR /app/backend
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Local voices (offline fallback); leave empty with --build-arg PIPER_VOICES= when using AWS Polly only.
ARG PIPER_VOICES="en_US-lessac-medium en_US-ryan-medium ar_JO-clartts-medium ar_JO-kareem-medium"
RUN mkdir -p /voices && if [ -n "$PIPER_VOICES" ]; then python -m piper_tts.download_voices --download-dir /voices $PIPER_VOICES; fi
COPY backend/ .
COPY --from=web /web/dist /app/frontend/dist
RUN useradd --system --uid 10001 grids && mkdir -p /data && chown grids /data
ENV DATA_DIR=/data STATIC_DIR=/app/frontend/dist PIPER_VOICES_DIR=/voices PYTHONUNBUFFERED=1
USER grids
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/v1/health')"
# One process: the job worker is in-process and SQLite is single-writer (README §F). Do not add uvicorn workers.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
