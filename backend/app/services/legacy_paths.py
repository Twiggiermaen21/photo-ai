"""Przejście ze starego montażu Dockera (jeden PHOTOS_DIR jako /mnt/zdjecia) na /host/...

Archiwa dodane wcześniej mają w bazie ścieżki /mnt/zdjecia/...; bez poprawki zakładka 1 pokazałaby
te same ZIP-y jako nowe. Każdą taką ścieżkę szukamy w obecnych katalogach z ZIP-ami (po najdłuższej
pasującej końcówce) i zapisujemy nową. Zapisane w aplikacji „Katalogi z archiwami ZIP” wskazujące
na /mnt/zdjecia są usuwane – wtedy obowiązuje PHOTOS_DIR z .env.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path, PurePosixPath

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..docker_paths import LEGACY_PHOTOS_MOUNT
from ..models import Archive, SettingOverride

log = logging.getLogger(__name__)


def _find(rest: PurePosixPath, roots: tuple[Path, ...]) -> Path | None:
    parts = rest.parts
    for start in range(len(parts)):  # najpierw najdłuższa końcówka ścieżki
        for root in roots:
            candidate = root.joinpath(*parts[start:])
            if candidate.is_file():
                return candidate.resolve()
    return None


def migrate(session: Session, roots: tuple[Path, ...], legacy: str = LEGACY_PHOTOS_MOUNT) -> int:
    """Zwraca liczbę poprawionych archiwów. Nic nie robi, gdy stary montaż nadal istnieje."""
    if Path(legacy).is_dir():
        return 0
    prefix = legacy.rstrip("/") + "/"
    fixed = 0
    taken = set(session.scalars(select(Archive.path)))
    for archive in session.scalars(select(Archive).where(Archive.path.startswith(prefix))):
        found = _find(PurePosixPath(archive.path[len(prefix):]), roots)
        if found is None or str(found) in taken:
            log.warning("Nie znaleziono archiwum %s w nowych katalogach z ZIP-ami", archive.path)
            continue
        log.info("Archiwum %s: nowa ścieżka %s", archive.path, found)
        taken.add(str(found))
        archive.path = str(found)
        fixed += 1
    row = session.get(SettingOverride, "browse_roots")
    if row is not None:
        try:
            stored = json.loads(row.value)
        except ValueError:
            stored = []
        if any(str(p) == legacy or str(p).startswith(prefix) for p in stored or []):
            log.info("Usunięto zapisane „Katalogi z archiwami ZIP” ze starą ścieżką %s – obowiązuje PHOTOS_DIR", legacy)
            session.delete(row)
    session.commit()
    return fixed
