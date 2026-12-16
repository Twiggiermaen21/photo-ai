"""Filmy z archiwów ZIP: wszystkie do jednego folderu, potem ułożone wg daty i miejsca (bez AI).

<folder wyników>/Filmy/
    Wszystkie/<nazwa filmu>                       każdy film raz (powtórzenia z innych ZIP-ów pomijane)
    Posortowane/Rok/Miesiąc/<miejscowość>/...     dowiązania twarde – nie zajmują miejsca
    Posortowane/Rok/Miesiąc/...                   film z datą, ale bez GPS
    Posortowane/Bez_daty/...

Gdy dysk nie obsługuje dowiązań twardych (np. pendrive z exFAT/FAT32), film jest przenoszony
do Posortowane zamiast kopiowany – filmy są duże, więc nie podwajamy zajętego miejsca.
Oryginalne ZIP-y są tylko czytane.
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import uuid
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import VIDEO_EXTENSIONS, Settings
from ..models import Archive, Video
from .extractor import SYSTEM_FILES_KEY, ArchiveError, classify_member, safe_relative_path, unique_path
from .layout import output_root
from .scene import gps_folder, place_from_gps
from .video_meta import read_video_meta, takeout_sidecar

log = logging.getLogger(__name__)

VIDEOS_DIR = "Filmy"
ALL_DIR = "Wszystkie"
SORTED_DIR = "Posortowane"
NO_DATE_DIR = "Bez_daty"
FREE_SPACE_MARGIN = 200 * 1024 * 1024
MAX_SIDECAR_BYTES = 1024 * 1024
CHUNK = 4 * 1024 * 1024


class OutOfSpace(Exception):
    pass


@dataclass
class ScanResult:
    found: int = 0
    extracted: int = 0
    duplicates: int = 0
    already: int = 0
    moved_instead_of_link: int = 0


def videos_root(archive: Archive, settings: Settings) -> Path:
    return output_root(archive, settings) / VIDEOS_DIR


def is_video(info: zipfile.ZipInfo) -> bool:
    if info.is_dir() or classify_member(info) == SYSTEM_FILES_KEY:
        return False
    return PurePosixPath(info.filename.replace("\\", "/")).suffix.lower() in VIDEO_EXTENSIONS


def sorted_dir(root: Path, video: Video) -> Path:
    base = root / SORTED_DIR
    if video.taken_at is None:
        return base / NO_DATE_DIR
    month = base / f"{video.taken_at.year:04d}" / f"{video.taken_at.month:02d}"
    if video.gps_latitude is not None and video.gps_longitude is not None:
        return month / (video.location_name or gps_folder(video.gps_latitude, video.gps_longitude))
    return month


def place_sorted(video: Video, root: Path) -> bool:
    """Kładzie film w Posortowane; True = dowiązanie twarde, False = film przeniesiony."""
    source = Path(video.current_path or "")
    destination = unique_path(sorted_dir(root, video) / source.name)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, destination)
        video.sorted_path = str(destination)
        return True
    except OSError:
        shutil.move(str(source), destination)
        video.current_path = video.sorted_path = str(destination)
        return False


def _free_space(path: Path) -> int:
    while not path.exists() and path.parent != path:
        path = path.parent
    return shutil.disk_usage(path).free


def _copy_hashing(src, dst: Path, checkpoint: Callable[[], None]) -> str:
    digest = hashlib.sha256()
    with open(dst, "wb") as out:
        while chunk := src.read(CHUNK):
            digest.update(chunk)
            out.write(chunk)
            checkpoint()  # duży film: pauza i zatrzymanie także w trakcie kopiowania
    return digest.hexdigest()


def scan_archive(
    session: Session,
    archive: Archive,
    settings: Settings,
    checkpoint: Callable[[], None],
    on_file: Callable[[str], None] = lambda _name: None,
) -> ScanResult:
    """Wypakowuje filmy z archiwum, odczytuje datę i miejsce i układa je w Filmy/Posortowane."""
    try:
        zf = zipfile.ZipFile(archive.path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ArchiveError(f"Nie można otworzyć archiwum: {exc}") from exc

    result = ScanResult()
    root = videos_root(archive, settings)
    all_dir = root / ALL_DIR
    with zf:
        members = zf.infolist()
        videos = [m for m in members if is_video(m)]
        result.found = len(videos)
        jsons: dict[str, list[str]] = defaultdict(list)
        for m in members:
            if not m.is_dir() and m.filename.lower().endswith(".json"):
                jsons[m.filename.rsplit("/", 1)[0] if "/" in m.filename else ""].append(m.filename)
        existing = {v.path_in_archive: v for v in session.scalars(select(Video).where(Video.archive_id == archive.id))}

        for info in videos:
            checkpoint()
            name = PurePosixPath(info.filename.replace("\\", "/")).name
            on_file(name)
            old = existing.get(info.filename)
            if old is not None:
                if old.duplicate_of_id is not None or (old.current_path and Path(old.current_path).is_file()):
                    result.already += 1
                    continue
                session.delete(old)  # plik zniknął z dysku – wypakuj jeszcze raz
                session.flush()

            if _free_space(root) < info.file_size + FREE_SPACE_MARGIN:
                raise OutOfSpace(
                    f"Za mało miejsca na dysku na film {name} ({info.file_size / 1024**3:.1f} GiB). "
                    "Zwolnij miejsce i kliknij „Szukaj jeszcze raz”."
                )
            all_dir.mkdir(parents=True, exist_ok=True)
            safe_name = safe_relative_path(name).name
            tmp = all_dir / f".{safe_name}.{uuid.uuid4().hex}.part"
            try:
                with zf.open(info) as src:
                    sha = _copy_hashing(src, tmp, checkpoint)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise

            zip_time = None
            try:
                zip_time = datetime(*info.date_time)
            except ValueError:
                pass
            video = Video(
                archive_id=archive.id,
                path_in_archive=info.filename,
                file_size=info.file_size,
                sha256=sha,
                zip_modified_at=zip_time,
            )
            original = session.scalar(
                select(Video).where(Video.sha256 == sha, Video.file_size == info.file_size, Video.current_path.is_not(None)).limit(1)
            )
            if original is not None and Path(original.current_path).is_file():
                tmp.unlink(missing_ok=True)
                video.duplicate_of_id = original.id
                session.add(video)
                session.commit()
                result.duplicates += 1
                continue

            final = unique_path(all_dir / safe_name)
            os.replace(tmp, final)
            if zip_time is not None:
                try:
                    ts = zip_time.timestamp()
                    os.utime(final, (ts, ts))
                except (OverflowError, OSError, ValueError):
                    pass
            video.current_path = str(final)

            sidecar = None
            directory = info.filename.rsplit("/", 1)[0] if "/" in info.filename else ""
            sidecar_name = takeout_sidecar(info.filename, jsons.get(directory, []))
            if sidecar_name and zf.getinfo(sidecar_name).file_size <= MAX_SIDECAR_BYTES:
                sidecar = zf.read(sidecar_name)
            try:
                meta = read_video_meta(final, info.filename, settings.timezone, sidecar)
                video.taken_at, video.date_source = meta.taken_at, meta.date_source
                video.gps_latitude, video.gps_longitude = meta.latitude, meta.longitude
                video.duration_s, video.width, video.height = meta.duration_s, meta.width, meta.height
                if meta.latitude is not None and meta.longitude is not None:
                    video.location_name = place_from_gps(meta.latitude, meta.longitude)
            except Exception as exc:  # noqa: BLE001 – uszkodzony plik nie zatrzymuje reszty
                video.error = f"Nie udało się odczytać metadanych: {exc}"[:500]
            if not place_sorted(video, root):
                result.moved_instead_of_link += 1
            session.add(video)
            session.commit()  # po każdym filmie: stan na dysku i w bazie zgodny
            result.extracted += 1
    log.info(
        "Filmy z archiwum %s: znaleziono %s, wypakowano %s, powtórzeń %s, już były %s",
        archive.id, result.found, result.extracted, result.duplicates, result.already,
    )
    return result
