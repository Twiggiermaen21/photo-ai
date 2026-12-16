"""Sprzątanie na koniec: zostają tylko gotowe foldery Posortowane/ i Filmy/Posortowane/.

- Zdjecia/: zdjęcia, które są już w Posortowane/, tracą kopię roboczą – baza wskazuje odtąd plik
  w Posortowane/ (podglądy, druk, biblioteka działają dalej). Zdjęcia jeszcze nieposortowane zostają.
- Filmy/Wszystkie/: to samo dla filmów z Filmy/Posortowane/.
- podglądy (miniatury) w katalogu danych programu – odtworzą się same przy oglądaniu.
Kosz/, Powtorzenia/ i Nieczytelne/ nie są tu ruszane: o nich decyduje się w zakładce 2.
Gdy pliki w Posortowane/ są dowiązaniami twardymi, usunięcie kopii roboczej nie zwalnia miejsca
(to ten sam plik na dysku) – porządkuje tylko foldery; liczymy to dokładnie i pokazujemy w UI.
"""
from __future__ import annotations

import logging
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Archive, Photo, PhotoStatus, Video
from .layout import DUPLICATES_DIR, PENDING_DIR, PHOTOS_DIR, SORTED_DIR, TRASH_DIR, UNREADABLE_DIR, output_root
from .videos import ALL_DIR, VIDEOS_DIR

log = logging.getLogger(__name__)

FOLDERS = (
    PENDING_DIR,
    PHOTOS_DIR,
    TRASH_DIR,
    DUPLICATES_DIR,
    UNREADABLE_DIR,
    SORTED_DIR,
    f"{VIDEOS_DIR}/{ALL_DIR}",
    f"{VIDEOS_DIR}/{SORTED_DIR}",
)


@dataclass
class FolderStat:
    name: str
    files: int = 0
    bytes: int = 0


@dataclass
class Plan:
    roots: list[Path] = field(default_factory=list)
    folders: list[FolderStat] = field(default_factory=list)
    photos_ready: int = 0          # w Zdjecia/ i już w Posortowane/ – kopię roboczą można usunąć
    photos_ready_frees: int = 0    # tyle bajtów faktycznie się zwolni (0 przy dowiązaniach twardych)
    photos_unsorted: int = 0       # dobre zdjęcia, których jeszcze nie ma w Posortowane/
    videos_ready: int = 0
    videos_ready_frees: int = 0
    thumbnails_files: int = 0
    thumbnails_bytes: int = 0
    review_waiting: int = 0        # Kosz + Powtorzenia + Nieczytelne – decyzja w zakładce 2
    pending: int = 0               # jeszcze przed odsiewem


@dataclass
class Result:
    photos: int = 0
    videos: int = 0
    thumbnails: int = 0
    freed_bytes: int = 0
    failed: list[str] = field(default_factory=list)


def _walk(path: Path) -> tuple[int, int]:
    files = size = 0
    if not path.is_dir():
        return 0, 0
    for dirpath, _dirs, names in os.walk(path):
        for name in names:
            try:
                size += os.stat(os.path.join(dirpath, name)).st_size
                files += 1
            except OSError:
                pass
    return files, size


def _frees(path: Path) -> int:
    """Ile miejsca zwolni usunięcie pliku: 0, gdy to tylko jedno z dowiązań twardych."""
    try:
        st = path.stat()
    except OSError:
        return 0
    return st.st_size if st.st_nlink <= 1 else 0


def _ready_photos(session: Session) -> list[Photo]:
    rows = session.scalars(
        select(Photo).where(
            Photo.status.in_((PhotoStatus.PHOTO, PhotoStatus.KEPT, PhotoStatus.ANALYZED)),
            Photo.sorted_path.is_not(None),
            Photo.current_path != Photo.sorted_path,
        )
    ).all()
    return [p for p in rows if Path(p.sorted_path).is_file() and Path(p.current_path).is_file()]


def _ready_videos(session: Session) -> list[Video]:
    rows = session.scalars(
        select(Video).where(
            Video.current_path.is_not(None), Video.sorted_path.is_not(None), Video.current_path != Video.sorted_path
        )
    ).all()
    return [v for v in rows if Path(v.sorted_path).is_file() and Path(v.current_path).is_file()]


def _roots(session: Session, settings: Settings) -> list[Path]:
    return sorted({output_root(a, settings) for a in session.scalars(select(Archive))})


def make_plan(session: Session, settings: Settings) -> Plan:
    plan = Plan(roots=_roots(session, settings))
    for name in FOLDERS:
        stat = FolderStat(name=name)
        for root in plan.roots:
            files, size = _walk(root / name)
            stat.files += files
            stat.bytes += size
        plan.folders.append(stat)

    photos = _ready_photos(session)
    plan.photos_ready = len(photos)
    plan.photos_ready_frees = sum(_frees(Path(p.current_path)) for p in photos)
    good = Photo.status.in_((PhotoStatus.PHOTO, PhotoStatus.KEPT, PhotoStatus.ANALYZED))
    plan.photos_unsorted = session.scalar(select(func.count()).select_from(Photo).where(good, Photo.sorted_path.is_(None))) or 0
    videos = _ready_videos(session)
    plan.videos_ready = len(videos)
    plan.videos_ready_frees = sum(_frees(Path(v.current_path)) for v in videos)
    plan.thumbnails_files, plan.thumbnails_bytes = _walk(settings.thumbnails_dir)
    plan.review_waiting = (
        session.scalar(
            select(func.count())
            .select_from(Photo)
            .where(
                Photo.status.in_((PhotoStatus.TRASH_CANDIDATE, PhotoStatus.DUPLICATE))
                | and_(Photo.status == PhotoStatus.NEW, Photo.error.is_not(None))
            )
        )
        or 0
    )
    plan.pending = session.scalar(
        select(func.count()).select_from(Photo).where(Photo.status == PhotoStatus.NEW, Photo.error.is_(None))
    ) or 0
    return plan


def _remove_empty_dirs(path: Path) -> None:
    if not path.is_dir():
        return
    for dirpath, _dirs, _files in sorted(os.walk(path), key=lambda w: -len(w[0])):
        try:
            os.rmdir(dirpath)  # tylko puste
        except OSError:
            pass


def run(session: Session, settings: Settings, photos: bool, videos: bool, thumbnails: bool) -> Result:
    result = Result()
    if photos:
        for p in _ready_photos(session):
            working = Path(p.current_path)
            frees = _frees(working)
            try:
                working.unlink()
            except OSError as exc:
                result.failed.append(f"{working.name}: {exc}")
                continue
            p.current_path = p.sorted_path
            result.photos += 1
            result.freed_bytes += frees
            if result.photos % 200 == 0:
                session.commit()
        session.commit()
    if videos:
        for v in _ready_videos(session):
            working = Path(v.current_path)
            frees = _frees(working)
            try:
                working.unlink()
            except OSError as exc:
                result.failed.append(f"{working.name}: {exc}")
                continue
            v.current_path = v.sorted_path
            result.videos += 1
            result.freed_bytes += frees
        session.commit()
    if thumbnails and settings.thumbnails_dir.is_dir():
        files, size = _walk(settings.thumbnails_dir)
        shutil.rmtree(settings.thumbnails_dir, ignore_errors=True)
        settings.thumbnails_dir.mkdir(parents=True, exist_ok=True)
        result.thumbnails = files
        result.freed_bytes += size
    for root in _roots(session, settings):
        for name in (PHOTOS_DIR, PENDING_DIR, f"{VIDEOS_DIR}/{ALL_DIR}"):
            _remove_empty_dirs(root / name)
    log.info(
        "Sprzątanie: %s zdjęć, %s filmów, %s podglądów, zwolniono %s B",
        result.photos, result.videos, result.thumbnails, result.freed_bytes,
    )
    return result
