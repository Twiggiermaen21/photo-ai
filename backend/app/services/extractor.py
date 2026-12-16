"""Bezpieczne wypakowywanie zdjęć z archiwów ZIP."""
from __future__ import annotations

import os
import re
import shutil
import zipfile
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Optional

from ..config import IMAGE_EXTENSIONS

_INVALID_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')
_WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


class ArchiveError(Exception):
    pass


@dataclass(frozen=True)
class ExtractedFile:
    path_in_archive: str
    path: Path
    zip_modified_at: Optional[datetime]


SYSTEM_FILES_KEY = "<systemowe/ukryte>"
NO_EXTENSION_KEY = "<brak rozszerzenia>"


@dataclass(frozen=True)
class ExtractionResult:
    files: list[ExtractedFile]
    # Pominięte pliki wg rozszerzenia, np. {".mp4": 12, ".mov": 3} – pod planowanie obsługi wideo.
    skipped_extensions: dict[str, int]

    @property
    def skipped(self) -> int:
        return sum(self.skipped_extensions.values())


def classify_member(info: zipfile.ZipInfo) -> str | None:
    """Zwraca None dla zdjęcia, a dla pliku pomijanego – klucz do statystyki pominięć."""
    parts = PurePosixPath(info.filename.replace("\\", "/")).parts
    if not parts:
        return NO_EXTENSION_KEY
    # Śmieci macOS / pliki ukryte
    if any(p == "__MACOSX" or (p.startswith(".") and p not in (".", "..")) for p in parts):
        return SYSTEM_FILES_KEY
    suffix = PurePosixPath(parts[-1]).suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        return None
    return suffix or NO_EXTENSION_KEY


def _sanitize_part(part: str) -> str:
    part = _INVALID_CHARS.sub("_", part).rstrip(" .")
    if not part:
        return "_"
    if part.split(".")[0].upper() in _WIN_RESERVED:
        part = "_" + part
    return part


def safe_relative_path(member_name: str) -> Path:
    """Zamienia nazwę wpisu ZIP na bezpieczną ścieżkę względną (ochrona przed zip-slip)."""
    parts = [p for p in member_name.replace("\\", "/").split("/") if p not in ("", ".", "..")]
    if parts and re.fullmatch(r"[A-Za-z]:", parts[0]):  # "C:" w nazwie wpisu
        parts = parts[1:]
    if not parts:
        raise ArchiveError(f"Nieprawidłowa nazwa wpisu: {member_name!r}")
    return Path(*(_sanitize_part(p) for p in parts))


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem, suffix, n = path.stem, path.suffix, 1
    while True:
        candidate = path.with_name(f"{stem}__{n}{suffix}")
        if not candidate.exists():
            return candidate
        n += 1


def extract_images(zip_path: Path, dest_dir: Path, max_uncompressed_bytes: int) -> ExtractionResult:
    """Wypakowuje wyłącznie pliki graficzne z `zip_path` do `dest_dir`."""
    try:
        zf = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ArchiveError(f"Nie można otworzyć archiwum: {exc}") from exc

    with zf:
        images: list[zipfile.ZipInfo] = []
        skipped: Counter[str] = Counter()
        for member in zf.infolist():
            if member.is_dir():
                continue
            key = classify_member(member)
            if key is None:
                images.append(member)
            else:
                skipped[key] += 1
        total = sum(m.file_size for m in images)
        if total > max_uncompressed_bytes:
            raise ArchiveError(f"Archiwum po rozpakowaniu ma {total} B (limit {max_uncompressed_bytes} B)")

        dest_root = dest_dir.resolve()
        dest_root.mkdir(parents=True, exist_ok=True)
        extracted: list[ExtractedFile] = []
        for info in images:
            target = unique_path(dest_root / safe_relative_path(info.filename))
            if dest_root not in target.resolve().parents:
                raise ArchiveError(f"Wpis wychodzi poza katalog docelowy: {info.filename!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)

            modified = None
            try:
                modified = datetime(*info.date_time)
                ts = modified.timestamp()
                os.utime(target, (ts, ts))
            except (ValueError, OverflowError, OSError):
                pass
            extracted.append(ExtractedFile(info.filename, target, modified))

    return ExtractionResult(files=extracted, skipped_extensions=dict(sorted(skipped.items())))
