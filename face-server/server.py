"""Photo AI – serwer rozpoznawania twarzy (insightface) na osobnej maszynie z GPU.

Program główny wysyła zmniejszone zdjęcie JPEG, serwer zwraca wykryte twarze:
ramki (w pikselach przesłanego obrazu), pewność detekcji i embedding ArcFace
(512 x float32, L2-znormalizowany, base64). Grupowanie twarzy w osoby zostaje
w programie głównym – serwer niczego nie zapisuje.

Uruchomienie:  uvicorn server:app --host 0.0.0.0 --port 8100
Konfiguracja (zmienne środowiskowe):
  FACE_SERVER_TOKEN   wymagany token (nagłówek Authorization: Bearer ...); puste = bez tokenu
  FACE_MODEL          paczka modeli insightface, domyślnie buffalo_l
  FACE_MODELS_DIR     gdzie pobrać/trzymać modele, domyślnie ./models
  FACE_PROVIDERS      kolejność dostawców ONNX, domyślnie CUDAExecutionProvider,CPUExecutionProvider
  FACE_DET_SIZE       rozmiar wejścia detektora, domyślnie 640
  FACE_MAX_IMAGE_MB   limit rozmiaru żądania, domyślnie 25
"""
from __future__ import annotations

import base64
import hmac
import io
import logging
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable, Optional, Protocol

import numpy as np
from fastapi import Depends, FastAPI, HTTPException, Request
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel

log = logging.getLogger("face-server")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

EMBEDDING_DIM = 512
API_VERSION = 1


class FaceModel(Protocol):
    """To, czego używamy z insightface.app.FaceAnalysis (podmieniane w testach)."""

    def get(self, img: np.ndarray) -> list[Any]: ...


class Config(BaseModel):
    token: Optional[str] = None
    model_name: str = "buffalo_l"
    models_dir: Path = Path(__file__).resolve().parent / "models"
    providers: list[str] = ["CUDAExecutionProvider", "CPUExecutionProvider"]
    det_size: int = 640
    max_image_bytes: int = 25 * 1024 * 1024

    @classmethod
    def from_env(cls) -> "Config":
        d = cls()
        return cls(
            token=os.environ.get("FACE_SERVER_TOKEN") or None,
            model_name=os.environ.get("FACE_MODEL") or d.model_name,
            models_dir=Path(os.environ.get("FACE_MODELS_DIR") or d.models_dir),
            providers=[p.strip() for p in (os.environ.get("FACE_PROVIDERS") or ",".join(d.providers)).split(",") if p.strip()],
            det_size=int(os.environ.get("FACE_DET_SIZE") or d.det_size),
            max_image_bytes=int(float(os.environ.get("FACE_MAX_IMAGE_MB") or 25) * 1024 * 1024),
        )


def load_insightface(cfg: Config) -> tuple[FaceModel, list[str]]:
    """Ładuje FaceAnalysis na pierwszym dostępnym dostawcy (GPU, a gdy go nie ma – CPU)."""
    import onnxruntime as ort

    if hasattr(ort, "preload_dlls"):  # onnxruntime-gpu z pakietami nvidia-* z pip
        try:
            ort.preload_dlls()
        except Exception as exc:  # brak CUDA – zostanie CPU
            log.info("preload_dlls: %s", exc)
    from insightface.app import FaceAnalysis

    available = set(ort.get_available_providers())
    providers = [p for p in cfg.providers if p in available] or ["CPUExecutionProvider"]
    log.info("Ładuję %s (dostawcy: %s; dostępne: %s)", cfg.model_name, providers, sorted(available))
    cfg.models_dir.mkdir(parents=True, exist_ok=True)
    fa = FaceAnalysis(
        name=cfg.model_name,
        root=str(cfg.models_dir),
        allowed_modules=["detection", "recognition"],
        providers=providers,
    )
    fa.prepare(ctx_id=0 if "CUDAExecutionProvider" in providers else -1, det_size=(cfg.det_size, cfg.det_size))
    return fa, providers


class FaceOut(BaseModel):
    bbox: list[float]  # x1, y1, x2, y2 w pikselach przesłanego obrazu
    det_score: float
    embedding: str     # base64 z 512 x float32 little-endian


class DetectOut(BaseModel):
    api_version: int = API_VERSION
    model: str
    width: int
    height: int
    faces: list[FaceOut]


class HealthOut(BaseModel):
    status: str        # "ok" | "loading" | "error"
    api_version: int = API_VERSION
    model: str
    providers: list[str]
    error: Optional[str]


class _State:
    def __init__(self) -> None:
        self.model: Optional[FaceModel] = None
        self.providers: list[str] = []
        self.error: Optional[str] = None
        self.ready = threading.Event()
        self.lock = threading.Lock()  # jedna sesja ONNX naraz – GPU i tak liczy sekwencyjnie


def create_app(
    cfg: Optional[Config] = None,
    model_factory: Optional[Callable[[Config], tuple[FaceModel, list[str]]]] = None,
) -> FastAPI:
    cfg = cfg or Config.from_env()
    factory = model_factory or load_insightface
    state = _State()

    def _load() -> None:
        try:
            state.model, state.providers = factory(cfg)
        except Exception as exc:
            state.error = f"{type(exc).__name__}: {exc}"[:500]
            log.exception("Nie udało się załadować modelu")
        finally:
            state.ready.set()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Model ładuje się w tle (pierwsze uruchomienie pobiera ~300 MB); /health pokazuje postęp.
        threading.Thread(target=_load, name="face-model-loader", daemon=True).start()
        yield

    app = FastAPI(title="Photo AI – serwer twarzy", version=str(API_VERSION), lifespan=lifespan)

    def require_token(request: Request) -> None:
        if not cfg.token:
            return
        header = request.headers.get("authorization", "")
        given = header[7:] if header.lower().startswith("bearer ") else ""
        if not hmac.compare_digest(given.encode(), cfg.token.encode()):
            raise HTTPException(401, "Zły lub brakujący token (Authorization: Bearer ...)")

    @app.get("/health", response_model=HealthOut)
    def health() -> HealthOut:
        status = "error" if state.error else ("ok" if state.model is not None else "loading")
        return HealthOut(status=status, model=cfg.model_name, providers=state.providers, error=state.error)

    @app.post("/v1/faces", response_model=DetectOut, dependencies=[Depends(require_token)])
    async def detect(request: Request) -> DetectOut:
        length = int(request.headers.get("content-length") or 0)
        if length > cfg.max_image_bytes:
            raise HTTPException(413, "Obraz jest za duży")
        body = await request.body()
        if len(body) > cfg.max_image_bytes:
            raise HTTPException(413, "Obraz jest za duży")
        if not body:
            raise HTTPException(400, "Puste żądanie – wyślij obraz JPEG/PNG w treści")
        # Obliczenia w puli wątków, żeby /health odpowiadał w trakcie.
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(_detect_sync, body)

    def _detect_sync(body: bytes) -> DetectOut:
        if not state.ready.wait(timeout=600):
            raise HTTPException(503, "Model wciąż się ładuje")
        if state.model is None:
            raise HTTPException(503, f"Model niedostępny: {state.error}")
        try:
            with Image.open(io.BytesIO(body)) as img:
                rgb = img.convert("RGB")
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise HTTPException(422, f"Nie da się odczytać obrazu: {exc}") from exc
        width, height = rgb.size
        bgr = np.asarray(rgb)[:, :, ::-1].copy()  # insightface oczekuje BGR jak OpenCV
        with state.lock:
            raw = state.model.get(bgr)
        faces = []
        for f in raw:
            emb = getattr(f, "normed_embedding", None)
            if emb is None:
                continue
            emb = np.asarray(emb, dtype="<f4").reshape(-1)
            if emb.shape[0] != EMBEDDING_DIM:
                continue
            faces.append(
                FaceOut(
                    bbox=[float(v) for v in f.bbox],
                    det_score=float(f.det_score),
                    embedding=base64.b64encode(emb.tobytes()).decode("ascii"),
                )
            )
        return DetectOut(model=cfg.model_name, width=width, height=height, faces=faces)

    return app


# `uvicorn server:app` – konfiguracja ze zmiennych środowiskowych.
# Import modułu (np. w testach) nie ładuje modelu: dzieje się to dopiero przy starcie serwera.
app = create_app()
