"""Układ folderu pomocniczego: plik zawsze leży w podfolderze odpowiadającym jego statusowi.

<lokalizacja>/PhotoAI/
    Oczekujace/<archiwum>/...            NEW – czeka na odsiew AI
    Zdjecia/<archiwum>/...               PHOTO, KEPT, ANALYZED
    Kosz/Zrzuty_ekranu/<archiwum>/...    TRASH_CANDIDATE wg kategorii
    Kosz/Notatki_i_paragony/<archiwum>/...
    Kosz/Memy_i_grafiki/<archiwum>/...
    Powtorzenia/<archiwum>/...           DUPLICATE
    Nieczytelne/<archiwum>/...           NEW z błędem odczytu
    Posortowane/...                      wynik segregacji (dowiązania twarde)
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path, PurePosixPath

from ..config import Settings
from ..models import Archive, Category, Photo, PhotoStatus
from .extractor import safe_relative_path, unique_path

PENDING_DIR = "Oczekujace"
PHOTOS_DIR = "Zdjecia"
TRASH_DIR = "Kosz"
DUPLICATES_DIR = "Powtorzenia"
UNREADABLE_DIR = "Nieczytelne"
SORTED_DIR = "Posortowane"

TRASH_SUBDIRS = {
    Category.SCREENSHOT_CHAT: "Zrzuty_ekranu",
    Category.DOCUMENT_NOTE: "Notatki_i_paragony",
    Category.MEME_OTHER: "Memy_i_grafiki",
}
TRASH_OTHER = "Inne"

ALL_BUCKETS: tuple[Path, ...] = (
    Path(PENDING_DIR),
    Path(PHOTOS_DIR),
    Path(DUPLICATES_DIR),
    Path(UNREADABLE_DIR),
    *(Path(TRASH_DIR) / sub for sub in (*TRASH_SUBDIRS.values(), TRASH_OTHER)),
)


def output_root(archive: Archive, settings: Settings) -> Path:
    """Folder pomocniczy archiwum (archiwa sprzed tej zmiany: katalog roboczy aplikacji)."""
    return Path(archive.output_dir) if archive.output_dir else settings.workspace_dir / "legacy"


def archive_label(archive: Archive) -> str:
    return archive.label or f"archiwum_{archive.id}"


def bucket_for(photo: Photo) -> Path:
    status = photo.status
    if status == PhotoStatus.DUPLICATE:
        return Path(DUPLICATES_DIR)
    if status == PhotoStatus.TRASH_CANDIDATE:
        return Path(TRASH_DIR) / TRASH_SUBDIRS.get(photo.category, TRASH_OTHER)
    if status in (PhotoStatus.PHOTO, PhotoStatus.KEPT, PhotoStatus.ANALYZED):
        return Path(PHOTOS_DIR)
    if status == PhotoStatus.NEW and photo.error:
        return Path(UNREADABLE_DIR)
    return Path(PENDING_DIR)


def inner_path(path_in_archive: str) -> Path:
    return safe_relative_path(str(PurePosixPath(path_in_archive.replace("\\", "/"))))


def target_path(photo: Photo, archive: Archive, settings: Settings) -> Path:
    return output_root(archive, settings) / bucket_for(photo) / archive_label(archive) / inner_path(photo.path_in_archive)


def relocate(photo: Photo, archive: Archive, settings: Settings) -> None:
    """Przenosi plik do podfolderu zgodnego ze statusem i aktualizuje current_path."""
    current = Path(photo.current_path)
    wanted = target_path(photo, archive, settings)
    if current == wanted or not current.exists():
        return
    # Przy kolizji nazw plik dostał sufiks __N – to nadal "ten" plik na właściwym miejscu.
    if current.parent == wanted.parent and re.fullmatch(rf"{re.escape(wanted.stem)}__\d+{re.escape(wanted.suffix)}", current.name):
        return
    destination = unique_path(wanted)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(current), destination)
    photo.current_path = str(destination)


def archive_dirs(archive: Archive, settings: Settings) -> list[Path]:
    """Wszystkie podfoldery z plikami tego archiwum (do sprzątania przy ponownym przetwarzaniu)."""
    root = output_root(archive, settings)
    label = archive_label(archive)
    return [root / bucket / label for bucket in ALL_BUCKETS]


def sorted_root(archive: Archive, settings: Settings) -> Path:
    return output_root(archive, settings) / SORTED_DIR
