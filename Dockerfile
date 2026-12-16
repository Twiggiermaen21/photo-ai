# syntax=docker/dockerfile:1

# --- 1. Frontend (React + Vite) ---------------------------------------------
FROM node:22-alpine AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# --- 2. Zależności Pythona (insightface wymaga kompilatora) -----------------
FROM python:3.12-slim AS python-deps
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential \
 && rm -rf /var/lib/apt/lists/*
RUN python -m venv /venv
ENV PATH=/venv/bin:$PATH PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY backend/requirements.txt /tmp/requirements.txt
RUN pip install --upgrade pip wheel setuptools \
 && pip install -r /tmp/requirements.txt \
 # insightface ciągnie pełne opencv-python (wymaga libGL); wersja headless wystarczy na serwerze
 && if pip show opencv-python >/dev/null 2>&1; then \
      pip uninstall -y opencv-python && pip install opencv-python-headless; \
    fi

# --- 3. Obraz uruchomieniowy ------------------------------------------------
FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends libglib2.0-0 libgomp1 tini \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1000 photoai \
 # /data to wolumen (token, podglądy, modele twarzy); 1777 – działa dla dowolnego PUID
 && mkdir -p /data && chmod 1777 /data

COPY --from=python-deps /venv /venv
COPY backend/app /app/app
COPY --from=frontend /src/dist /app/static

ENV PATH=/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp \
    PHOTOAI_DATA_DIR=/data \
    PHOTOAI_FRONTEND_DIR=/app/static \
    PHOTOAI_BROWSE_ROOTS=/mnt/zdjecia \
    PHOTOAI_OUTPUT_DIR=/mnt/wyniki

WORKDIR /app
USER 1000:1000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"

# Jeden proces: worker działa w tle tej samej aplikacji, kilka procesów dublowałoby kolejkę.
ENTRYPOINT ["tini", "--"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers"]
