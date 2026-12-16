"""Przeglądarka katalogów serwera (np. Linux w Dockerze) – wybór lokalizacji z archiwami ZIP."""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..settings_registry import docker_hint, to_container, to_host
from ..models import Archive
from ..schemas import BrowseEntry, BrowseOut, BrowsePlace, ImportCandidate
from .deps import get_session, get_settings

router = APIRouter(prefix="/browse", tags=["browse"])

MAX_ZIPS = 5000
MAX_DIRS = 2000


def _resolve_allowed(raw: str, settings: Settings) -> Path:
    path = Path(to_container(raw)).expanduser()  # w Dockerze: ścieżka z komputera -> /host/media/...
    if not path.is_absolute():
        raise HTTPException(422, "Ścieżka musi być absolutna")
    path = path.resolve()
    if not settings.is_allowed(path):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            f"Ta lokalizacja jest poza dozwolonymi katalogami (Ustawienia → Katalogi z archiwami ZIP){docker_hint('PHOTOS_DIR')}",
        )
    if not path.is_dir():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Katalog nie istnieje")
    return path


def _zip_candidates(paths, base: Path, registered: dict[str, Archive], skip_dir: str) -> list[ImportCandidate]:
    items = []
    for p in paths:
        if len(items) >= MAX_ZIPS:
            break
        if skip_dir in p.relative_to(base).parts[:-1]:
            continue  # nie szukamy w folderze pomocniczym
        try:
            if p.suffix.lower() != ".zip" or not p.is_file():
                continue
            resolved = p.resolve()
            st = resolved.stat()
        except OSError:
            continue
        archive = registered.get(str(resolved))
        items.append(
            ImportCandidate(
                path=str(resolved),
                name=p.relative_to(base).as_posix(),
                size=st.st_size,
                modified_at=datetime.fromtimestamp(st.st_mtime),
                archive_id=archive.id if archive else None,
                archive_status=archive.status if archive else None,
            )
        )
    return items


def _places(settings: Settings) -> list[BrowsePlace]:
    places = []
    for root in settings.roots:
        try:
            zips = sum(1 for e in os.scandir(root) if e.name.lower().endswith(".zip") and e.is_file())
            available = True
        except OSError:
            zips, available = None, False
        places.append(BrowsePlace(path=str(root), host_path=to_host(str(root)), available=available, zips=zips))
    return places


@router.get("", response_model=BrowseOut)
def browse(
    path: Optional[str] = Query(None, description="Katalog do pokazania; brak = lista katalogów startowych"),
    recursive: bool = Query(False, description="Szukaj ZIP-ów także w podkatalogach"),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> BrowseOut:
    roots = [str(r) for r in settings.roots]
    if not path:
        return BrowseOut(
            path=None, parent=None, roots=roots,
            dirs=[BrowseEntry(name=to_host(r), path=r) for r in roots], zips=[], helper_dir=None,
            places=_places(settings),
        )

    current = _resolve_allowed(path, settings)
    dirs: list[BrowseEntry] = []
    # W Dockerze folder wyników bywa widoczny dwa razy: jako /mnt/wyniki i pod /host/... – ukrywamy oba.
    output_host = to_host(str(settings.output_dir)) if settings.output_dir else None
    try:
        entries = sorted(os.scandir(current), key=lambda e: e.name.lower())
    except PermissionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Brak uprawnień do odczytu tego katalogu") from exc
    for entry in entries:
        if entry.name.startswith(".") or entry.name == settings.helper_dir_name:
            continue
        if settings.output_dir and (
            Path(entry.path).resolve() == settings.output_dir or to_host(str(Path(entry.path).resolve())) == output_host
        ):
            continue
        try:
            if entry.is_dir() and len(dirs) < MAX_DIRS:
                dirs.append(BrowseEntry(name=entry.name, path=str(Path(entry.path).resolve())))
        except OSError:
            continue

    registered = {a.path: a for a in session.scalars(select(Archive))}
    candidates = current.rglob("*") if recursive else (Path(e.path) for e in entries)
    zips = _zip_candidates(sorted(candidates) if recursive else candidates, current, registered, settings.helper_dir_name)

    parent = current.parent if current.parent != current and settings.is_allowed(current.parent) else None
    return BrowseOut(
        path=str(current),
        parent=str(parent) if parent else None,
        roots=roots,
        dirs=dirs,
        zips=zips,
        helper_dir=str(settings.default_output_for(current)),
        helper_dir_host=to_host(str(settings.default_output_for(current))),
        path_host=to_host(str(current)),
        places=_places(settings),
    )
