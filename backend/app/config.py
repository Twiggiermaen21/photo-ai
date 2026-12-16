"""Konfiguracja aplikacji (zmienne środowiskowe z prefiksem PHOTOAI_)."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

BACKEND_DIR = Path(__file__).resolve().parent.parent

# Rozszerzenia traktowane jako zdjęcia. Pozostałe pliki z archiwum są pomijane
# (liczone w Archive.files_skipped).
IMAGE_EXTENSIONS = frozenset(
    {".jpg", ".jpeg", ".jpe", ".png", ".tif", ".tiff", ".webp", ".bmp", ".gif", ".heic", ".heif"}
)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    database_url: str
    # Maksymalna odległość Hamminga pHash, przy której zdjęcia uznajemy za niemal identyczne.
    phash_threshold: int = 4
    # Liczba wątków liczących hashe/EXIF równolegle w obrębie jednego archiwum.
    analysis_threads: int = 4
    # Ochrona przed "zip bombami": suma rozmiarów po rozpakowaniu.
    max_archive_uncompressed_bytes: int = 100 * 1024**3
    # Token wymagany w nagłówku X-API-Token. None -> wygenerowany i zapisany w data/api_token.
    api_token: Optional[str] = None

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
    def workspace_dir(self) -> Path:
        return self.data_dir / "workspace"

    @property
    def extracted_dir(self) -> Path:
        """Zdjęcia unikalne – wejście do kolejnych etapów."""
        return self.workspace_dir / "extracted"

    @property
    def duplicates_dir(self) -> Path:
        """Duplikaty odłożone na bok."""
        return self.workspace_dir / "duplicates"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.extracted_dir, self.duplicates_dir):
            d.mkdir(parents=True, exist_ok=True)


def load_settings() -> Settings:
    data_dir = Path(os.environ.get("PHOTOAI_DATA_DIR", BACKEND_DIR / "data")).resolve()
    return Settings(
        data_dir=data_dir,
        database_url=os.environ.get("PHOTOAI_DATABASE_URL", f"sqlite:///{(data_dir / 'photo_ai.db').as_posix()}"),
        phash_threshold=int(os.environ.get("PHOTOAI_PHASH_THRESHOLD", 4)),
        analysis_threads=int(os.environ.get("PHOTOAI_ANALYSIS_THREADS", min(8, os.cpu_count() or 4))),
        max_archive_uncompressed_bytes=int(
            os.environ.get("PHOTOAI_MAX_ARCHIVE_BYTES", Settings.max_archive_uncompressed_bytes)
        ),
        api_token=os.environ.get("PHOTOAI_API_TOKEN") or None,
    )
