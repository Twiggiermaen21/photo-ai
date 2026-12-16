"""Konfiguracja aplikacji.

Najczęściej zmieniane wartości – adresy i modele AI w sieci LAN – są w sekcji
"MODELE AI" poniżej. Każdą wartość można też nadpisać zmienną środowiskową
z prefiksem PHOTOAI_ (np. w docker-compose / .env), bez edycji kodu.
"""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

BACKEND_DIR = Path(__file__).resolve().parent.parent

# Rozszerzenia traktowane jako zdjęcia. Pozostałe pliki z archiwum są pomijane
# (liczone w Archive.files_skipped / skipped_extensions).
IMAGE_EXTENSIONS = frozenset(
    {".jpg", ".jpeg", ".jpe", ".png", ".tif", ".tiff", ".webp", ".bmp", ".gif", ".heic", ".heif"}
)

# Filmy szukane w archiwach przez zakładkę „Filmy” (bez AI). Zdjęcia ich nie dotyczą.
VIDEO_EXTENSIONS = frozenset(
    {".mp4", ".mov", ".m4v", ".3gp", ".3g2", ".avi", ".mkv", ".webm", ".mts", ".m2ts", ".wmv", ".mpg", ".mpeg", ".flv"}
)

# =============================================================================
# MODELE AI (LM Studio / llama-server, API zgodne z OpenAI)
# Nazwa modelu dokładnie jak w GET http://<host>:<port>/v1/models
# =============================================================================
TRIAGE_HOST = "192.168.1.50"          # Etap 2: szybki model – odsiewanie śmieci
TRIAGE_PORT = 1234                    # LM Studio domyślnie 1234, llama-server 8080
TRIAGE_MODEL = "qwen2.5-vl-3b-instruct"

ANALYSIS_HOST = "192.168.1.50"        # Etap 3: dokładny model – rozpoznanie scenerii
ANALYSIS_PORT = 1234
ANALYSIS_MODEL = "qwen2.5-vl-7b-instruct"

AI_API_KEY = "lm-studio"              # LM Studio / llama-server zwykle ignorują klucz

FACES_HOST = "192.168.1.50"           # Etap 3: serwer twarzy (katalog face-server/, insightface na GPU)
FACES_PORT = 8100
# =============================================================================

# Baza PostgreSQL. Lokalnie: kontener z docker-compose (port 5433, żeby nie kolidować
# z ewentualnym PostgreSQL zainstalowanym w systemie). W Dockerze: host "db".
DEFAULT_DATABASE_URL = "postgresql+psycopg://photoai:photoai@127.0.0.1:5433/photoai"


@dataclass(frozen=True)
class AIEndpoint:
    host: str
    port: int
    model: str
    api_key: str = AI_API_KEY
    scheme: str = "http"
    timeout_s: float = 180.0          # pojedyncze żądanie (duże modele na CPU bywają wolne)
    max_side: int = 768               # dłuższy bok obrazu wysyłanego do modelu
    concurrency: int = 2              # równoległe żądania do tego serwera

    @property
    def base_url(self) -> str:
        return f"{self.scheme}://{self.host}:{self.port}/v1"


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    database_url: str
    # --- Etap 1 ---
    # Maksymalna odległość Hamminga pHash, przy której zdjęcia uznajemy za niemal identyczne.
    phash_threshold: int = 4
    # Liczba wątków liczących hashe/EXIF równolegle w obrębie jednego archiwum.
    analysis_threads: int = 4
    # Ochrona przed "zip bombami": suma rozmiarów po rozpakowaniu.
    max_archive_uncompressed_bytes: int = 100 * 1024**3

    # --- Etap 2: triage ---
    triage_enabled: bool = True
    triage: AIEndpoint = field(default_factory=lambda: AIEndpoint(TRIAGE_HOST, TRIAGE_PORT, TRIAGE_MODEL))
    # Ile razy model może zwrócić niepoprawny JSON dla jednego zdjęcia, zanim je pominiemy.
    triage_max_attempts: int = 3

    # --- Etap 3: analiza ---
    analysis_enabled: bool = True
    analysis: AIEndpoint = field(
        default_factory=lambda: AIEndpoint(ANALYSIS_HOST, ANALYSIS_PORT, ANALYSIS_MODEL, max_side=1024, concurrency=1)
    )
    faces_enabled: bool = True
    # Serwer twarzy na innej maszynie (face-server/). api_key = FACE_SERVER_TOKEN tego serwera.
    # max_side: dłuższy bok wysyłanego obrazu; model = tylko informacyjnie (decyduje serwer).
    faces: AIEndpoint = field(
        default_factory=lambda: AIEndpoint(FACES_HOST, FACES_PORT, "buffalo_l", api_key="", timeout_s=60.0, max_side=1600, concurrency=2)
    )
    face_min_score: float = 0.6       # pewność detekcji twarzy
    face_min_size_px: int = 40        # pomijamy maleńkie twarze w tle
    face_cluster_eps: float = 0.5     # DBSCAN, odległość kosinusowa embeddingów ArcFace
    face_cluster_min_samples: int = 2
    person_min_photos: int = 2        # osoba dostaje folder w Posortowane/Osoby od tylu zdjęć

    # --- Drugi przegląd ---
    # Zdjęcie trafia do kosza tylko, gdy model jest co najmniej tak pewny, że to śmieć (0–1).
    recheck_min_confidence: float = 0.75

    # --- Filmy ---
    videos_enabled: bool = True
    # Filmy i Google Takeout zapisują czas nagrania w UTC – do folderów miesięcy przeliczam na tę strefę.
    timezone: str = "Europe/Warsaw"

    # --- Połączenie z AI: ponawianie przy zerwanym LAN ---
    ai_retries: int = 4               # próby jednego żądania (z wykładniczym odstępem)
    ai_retry_base_delay_s: float = 2.0
    ai_offline_cooldown_s: float = 30.0  # przerwa etapu, gdy serwer AI nie odpowiada

    # --- API / UI ---
    # Token wymagany w nagłówku X-API-Token. None -> wygenerowany i zapisany w data/api_token.
    api_token: Optional[str] = None
    # Katalogi, które wolno przeglądać w UI i z których wolno importować ZIP-y.
    # Pusty = katalog domowy użytkownika. W Dockerze: zamontowany katalog ze zdjęciami.
    browse_roots: tuple[Path, ...] = ()
    # Gdzie rozpakowywać ZIP-y i odkładać wyniki (Zdjecia, Kosz, Powtorzenia, Posortowane, ...).
    # Ustawiane w .env jako PHOTOAI_OUTPUT_DIR. None = folder <helper_dir_name> obok każdego ZIP-a.
    output_dir: Optional[Path] = None
    helper_dir_name: str = "PhotoAI"
    # Zbudowany frontend (frontend/dist) serwowany pod "/"; None = tylko API.
    frontend_dir: Optional[Path] = None

    @property
    def api_token_file(self) -> Path:
        return self.data_dir / "api_token"

    def resolve_api_token(self) -> str:
        if self.api_token:
            return self.api_token
        path = self.api_token_file
        if path.is_file() and (token := path.read_text(encoding="utf-8").strip()):
            return token
        token = secrets.token_urlsafe(32)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(token, encoding="utf-8")
        return token

    @property
    def roots(self) -> tuple[Path, ...]:
        return self.browse_roots or (Path.home().resolve(),)

    def is_allowed(self, path: Path) -> bool:
        """Czy ścieżka leży w jednym z katalogów dozwolonych do przeglądania/importu."""
        return any(root == path or root in path.parents for root in self.roots)

    def default_output_for(self, zip_dir: Path) -> Path:
        """Folder wyników dla ZIP-ów z katalogu zip_dir."""
        return self.output_dir or zip_dir / self.helper_dir_name

    @property
    def workspace_dir(self) -> Path:
        """Pamięć podręczna aplikacji (podglądy). Zdjęcia leżą w folderach pomocniczych obok ZIP-ów."""
        return self.data_dir / "workspace"

    @property
    def thumbnails_dir(self) -> Path:
        """Podglądy JPEG (adresowane SHA-256, można bezpiecznie usuwać)."""
        return self.workspace_dir / "thumbnails"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.thumbnails_dir):
            d.mkdir(parents=True, exist_ok=True)


def _paths(value: str) -> tuple[Path, ...]:
    """Kilka katalogów po przecinku (albo średniku / w wierszach); w Dockerze ścieżki z komputera."""
    from .docker_paths import split_paths, to_container

    result: list[Path] = []
    for item in split_paths(value):
        path = Path(to_container(item)).expanduser().resolve()
        if path not in result:
            result.append(path)
    return tuple(result)


def _env(name: str, default):
    raw = os.environ.get(f"PHOTOAI_{name}")
    if raw is None or raw == "":
        return default
    if isinstance(default, bool):
        return raw.strip().lower() in ("1", "true", "yes", "on", "tak")
    return type(default)(raw)


def _endpoint(prefix: str, base: AIEndpoint) -> AIEndpoint:
    return AIEndpoint(
        host=_env(f"{prefix}_HOST", base.host),
        port=_env(f"{prefix}_PORT", base.port),
        model=_env(f"{prefix}_MODEL", base.model),
        api_key=_env(f"{prefix}_API_KEY", _env("AI_API_KEY", base.api_key)),
        scheme=_env(f"{prefix}_SCHEME", base.scheme),
        timeout_s=_env(f"{prefix}_TIMEOUT", base.timeout_s),
        max_side=_env(f"{prefix}_MAX_SIDE", base.max_side),
        concurrency=_env(f"{prefix}_CONCURRENCY", base.concurrency),
    )


def load_dotenv(*paths: Path) -> None:
    """Wczytuje pliki .env (KLUCZ=wartość) do os.environ, nie nadpisując już ustawionych zmiennych.

    W Dockerze zmienne podaje docker-compose; lokalnie wystarczy plik .env w katalogu
    głównym repozytorium albo w backend/.
    """
    for path in paths:
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip().removeprefix("export ").strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            elif " #" in value:
                value = value.split(" #", 1)[0].rstrip()
            os.environ.setdefault(key, value)


def load_settings() -> Settings:
    load_dotenv(BACKEND_DIR.parent / ".env", BACKEND_DIR / ".env")
    data_dir = Path(os.environ.get("PHOTOAI_DATA_DIR", BACKEND_DIR / "data")).resolve()
    frontend = os.environ.get("PHOTOAI_FRONTEND_DIR")
    frontend_dir = Path(frontend).resolve() if frontend else BACKEND_DIR.parent / "frontend" / "dist"
    defaults = Settings(data_dir=data_dir, database_url="")
    return Settings(
        data_dir=data_dir,
        database_url=os.environ.get("PHOTOAI_DATABASE_URL", DEFAULT_DATABASE_URL),
        phash_threshold=_env("PHASH_THRESHOLD", defaults.phash_threshold),
        analysis_threads=_env("ANALYSIS_THREADS", min(8, os.cpu_count() or 4)),
        max_archive_uncompressed_bytes=_env("MAX_ARCHIVE_BYTES", defaults.max_archive_uncompressed_bytes),
        triage_enabled=_env("TRIAGE_ENABLED", defaults.triage_enabled),
        triage=_endpoint("TRIAGE", defaults.triage),
        triage_max_attempts=_env("TRIAGE_MAX_ATTEMPTS", defaults.triage_max_attempts),
        analysis_enabled=_env("ANALYSIS_ENABLED", defaults.analysis_enabled),
        analysis=_endpoint("ANALYSIS", defaults.analysis),
        faces_enabled=_env("FACES_ENABLED", defaults.faces_enabled),
        faces=AIEndpoint(
            host=_env("FACES_HOST", defaults.faces.host),
            port=_env("FACES_PORT", defaults.faces.port),
            model=_env("FACES_MODEL", defaults.faces.model),
            api_key=os.environ.get("PHOTOAI_FACES_TOKEN", ""),
            scheme=_env("FACES_SCHEME", defaults.faces.scheme),
            timeout_s=_env("FACES_TIMEOUT", defaults.faces.timeout_s),
            max_side=_env("FACES_MAX_SIDE", defaults.faces.max_side),
            concurrency=_env("FACES_CONCURRENCY", defaults.faces.concurrency),
        ),
        face_min_score=_env("FACE_MIN_SCORE", defaults.face_min_score),
        face_min_size_px=_env("FACE_MIN_SIZE_PX", defaults.face_min_size_px),
        face_cluster_eps=_env("FACE_CLUSTER_EPS", defaults.face_cluster_eps),
        face_cluster_min_samples=_env("FACE_CLUSTER_MIN_SAMPLES", defaults.face_cluster_min_samples),
        person_min_photos=_env("PERSON_MIN_PHOTOS", defaults.person_min_photos),
        recheck_min_confidence=_env("RECHECK_MIN_CONFIDENCE", defaults.recheck_min_confidence),
        videos_enabled=_env("VIDEOS_ENABLED", defaults.videos_enabled),
        timezone=_env("TIMEZONE", defaults.timezone),
        ai_retries=_env("AI_RETRIES", defaults.ai_retries),
        ai_retry_base_delay_s=_env("AI_RETRY_BASE_DELAY", defaults.ai_retry_base_delay_s),
        ai_offline_cooldown_s=_env("AI_OFFLINE_COOLDOWN", defaults.ai_offline_cooldown_s),
        api_token=os.environ.get("PHOTOAI_API_TOKEN") or None,
        # PHOTOAI_IMPORT_DIRS – dawna nazwa, nadal działa
        browse_roots=_paths(os.environ.get("PHOTOAI_BROWSE_ROOTS") or os.environ.get("PHOTOAI_IMPORT_DIRS", "")),
        output_dir=Path(out).expanduser().resolve() if (out := os.environ.get("PHOTOAI_OUTPUT_DIR")) else None,
        helper_dir_name=_env("HELPER_DIR_NAME", defaults.helper_dir_name),
        frontend_dir=frontend_dir if (frontend_dir / "index.html").is_file() else None,
    )
