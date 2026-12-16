# syntax=docker/dockerfile:1
# Serwer twarzy Photo AI (insightface) – na maszynie z GPU.
#   GPU (domyślnie):  docker compose up -d --build            (wymaga NVIDIA Container Toolkit)
#   tylko CPU:        ORT_PACKAGE=onnxruntime docker compose up -d --build  i usuń sekcję deploy

ARG ORT_PACKAGE="onnxruntime-gpu[cuda,cudnn]"

FROM python:3.12-slim AS deps
ARG ORT_PACKAGE
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential \
 && rm -rf /var/lib/apt/lists/*
RUN python -m venv /venv
ENV PATH=/venv/bin:$PATH PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements.txt /tmp/requirements.txt
RUN pip install --upgrade pip wheel setuptools \
 && pip install -r /tmp/requirements.txt "${ORT_PACKAGE}" \
 # insightface ciągnie pełne opencv-python (wymaga libGL) – zostawiamy wersję headless
 && if pip show opencv-python >/dev/null 2>&1; then \
      pip uninstall -y opencv-python opencv-python-headless && pip install opencv-python-headless; \
    fi \
 # insightface ciągnie też CPU-owy onnxruntime, który nadpisuje pliki onnxruntime-gpu
 # (oba to moduł "onnxruntime") – zostawiamy tylko pakiet z ORT_PACKAGE.
 && case "${ORT_PACKAGE}" in onnxruntime-gpu*) \
      pip uninstall -y onnxruntime onnxruntime-gpu && pip install --no-deps --force-reinstall onnxruntime-gpu;; \
    esac \
 && python -c "import onnxruntime as o; print('ONNX Runtime', o.__version__, o.get_available_providers())"

FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends libglib2.0-0 libgomp1 tini \
 && rm -rf /var/lib/apt/lists/* \
 && mkdir -p /models && chmod 1777 /models
COPY --from=deps /venv /venv
COPY server.py /app/server.py
ENV PATH=/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    FACE_MODELS_DIR=/models
WORKDIR /app
USER 1000:1000
EXPOSE 8100
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8100/health', timeout=4).status == 200 else 1)"
ENTRYPOINT ["tini", "--"]
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8100", "--workers", "1"]
