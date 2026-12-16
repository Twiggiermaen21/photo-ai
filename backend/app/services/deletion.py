"""Trwałe usuwanie zdjęć: plik, jego miejsca w Posortowane (także w folderach osób), podglądy i twarze.

Oryginalne archiwa ZIP nigdy nie są ruszane – usuwany jest tylko plik w folderze wyników.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Face, Photo, PhotoStatus, utcnow
from .imaging import sha256_file
from .layout import sorted_root
from .organizer import PERSONS_DIR
from .thumbnails import THUMBNAIL_SIZES, thumbnail_path

log = logging.getLogger(__name__)


@dataclass
class DeleteOutcome:
    deleted: list[Photo] = field(default_factory=list)
    failed: list[tuple[int, str]] = field(default_factory=list)


def _same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def person_links(photo: Photo, settings: Settings) -> list[Path]:
    """Kopie zdjęcia w Posortowane/Osoby/*/ (dowiązania twarde albo – na dyskach bez nich – kopie)."""
    if not photo.sorted_path or photo.archive is None:
        return []
    root = sorted_root(photo.archive, settings) / PERSONS_DIR
    if not root.is_dir():
        return []
    sorted_file = Path(photo.sorted_path)
    stem, suffix = sorted_file.stem, sorted_file.suffix
    pattern = re.compile(rf"{re.escape(stem)}(__\d+)?{re.escape(suffix)}")
    sources = [p for p in (Path(photo.current_path), sorted_file) if p.is_file()]
    found = []
    for person_dir in root.iterdir():
        if not person_dir.is_dir():
            continue
        for candidate in person_dir.iterdir():
            if not pattern.fullmatch(candidate.name):
                continue
            if any(_same_file(candidate, s) for s in sources):
                found.append(candidate)
            elif not sources or candidate.stat().st_nlink == 1:
                try:
                    if sha256_file(candidate) == photo.sha256:
                        found.append(candidate)
                except OSError:
                    pass
    return found


def delete_photos(session: Session, photos: list[Photo], settings: Settings) -> DeleteOutcome:
    outcome = DeleteOutcome()
    for photo in photos:
        extra = []
        if photo.sorted_path and Path(photo.sorted_path) != Path(photo.current_path):
            extra.append(Path(photo.sorted_path))
        extra += person_links(photo, settings)  # przed usunięciem – potrzebne do porównania plików
        try:
            Path(photo.current_path).unlink(missing_ok=True)
        except OSError as exc:
            outcome.failed.append((photo.id, f"{type(exc).__name__}: {exc}"))
            continue
        for path in extra:
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                log.warning("Nie udało się usunąć %s: %s", path, exc)
        photo.status = PhotoStatus.DELETED
        photo.deleted_at = utcnow()
        photo.sorted_path = None
        session.execute(delete(Face).where(Face.photo_id == photo.id))
        outcome.deleted.append(photo)
    session.commit()

    # Podglądy znikają, o ile żadne inne zdjęcie nie ma tej samej treści.
    for photo in outcome.deleted:
        still_used = session.scalar(
            select(func.count()).select_from(Photo).where(Photo.sha256 == photo.sha256, Photo.status != PhotoStatus.DELETED)
        )
        if not still_used:
            for size in THUMBNAIL_SIZES:
                thumbnail_path(settings.thumbnails_dir, photo.sha256, size).unlink(missing_ok=True)
    return outcome
