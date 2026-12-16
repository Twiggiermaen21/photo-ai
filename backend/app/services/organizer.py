"""Segregacja: <folder pomocniczy>/Posortowane/Rok/Miesiac/Lokalizacja_lub_Kategoria/
oraz <folder pomocniczy>/Posortowane/Osoby/Osoba_N/.

Pliki są dowiązaniami twardymi do zdjęć z Zdjecia/ (zero dodatkowego miejsca
na dysku); gdy system plików ich nie obsługuje – kopiami.
"""
from __future__ import annotations

import logging
import os
import shutil
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Face, Person, Photo, PhotoStatus
from .extractor import safe_relative_path, unique_path
from .layout import sorted_root

log = logging.getLogger(__name__)

PERSONS_DIR = "Osoby"
NO_DATE_DIR = "Bez_daty"


@dataclass
class OrganizeResult:
    sorted_new: int = 0
    already_sorted: int = 0
    missing_files: int = 0
    persons: int = 0
    person_links: int = 0
    hardlinks: bool = True
    sorted_dirs: list[str] = field(default_factory=list)


def link_or_copy(src: Path, dst: Path) -> bool:
    """Tworzy dowiązanie twarde; zwraca False, jeśli trzeba było skopiować."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst)
        return True
    except OSError:
        shutil.copy2(src, dst)
        return False


def target_dir(root: Path, photo: Photo) -> Path:
    when = photo.taken_at or photo.file_modified_at
    folder = photo.location_name or photo.scene or "inne"
    if when is None:
        return root / NO_DATE_DIR / folder
    return root / f"{when.year:04d}" / f"{when.month:02d}" / folder


def organize(session: Session, settings: Settings) -> OrganizeResult:
    result = OrganizeResult()
    photos = session.scalars(select(Photo).where(Photo.status == PhotoStatus.ANALYZED).order_by(Photo.id)).all()
    roots: set[Path] = set()
    for photo in photos:
        root = sorted_root(photo.archive, settings)
        roots.add(root)
        if photo.sorted_path and Path(photo.sorted_path).is_file():
            result.already_sorted += 1
            continue
        source = Path(photo.current_path)
        if not source.is_file():
            result.missing_files += 1
            continue
        name = safe_relative_path(Path(photo.path_in_archive.replace("\\", "/")).name).name
        destination = unique_path(target_dir(root, photo) / name)
        result.hardlinks &= link_or_copy(source, destination)
        photo.sorted_path = str(destination)
        result.sorted_new += 1
    session.commit()

    # Osoby: katalog odtwarzany od zera, bo klastry mogą się zmienić między przebiegami.
    rows = session.execute(
        select(Face.person_id, Photo.id, Photo.sorted_path)
        .join(Photo, Photo.id == Face.photo_id)
        .where(Face.person_id.is_not(None), Photo.status == PhotoStatus.ANALYZED, Photo.sorted_path.is_not(None))
        .distinct()
    ).all()
    per_person: dict[int, list[Path]] = defaultdict(list)
    for person_id, _photo_id, path in rows:
        per_person[person_id].append(Path(path))
    names = {p.id: p.name for p in session.scalars(select(Person))}
    for root in roots:
        shutil.rmtree(root / PERSONS_DIR, ignore_errors=True)
    persons_with_folder: set[int] = set()
    for person_id, files in sorted(per_person.items()):
        if len(files) < settings.person_min_photos:
            continue
        label = names.get(person_id)
        folder_name = safe_relative_path(label).name if label else f"Osoba_{person_id}"
        for f in files:
            if not f.is_file():
                continue
            # zdjęcie trafia do folderu osoby w tym samym folderze pomocniczym, w którym leży
            root = next((r for r in roots if r in f.parents), f.parent)
            result.hardlinks &= link_or_copy(f, unique_path(root / PERSONS_DIR / folder_name / f.name))
            result.person_links += 1
        persons_with_folder.add(person_id)
    result.persons = len(persons_with_folder)
    result.sorted_dirs = sorted(str(r) for r in roots)
    log.info(
        "Segregacja: %s nowych, %s osób, %s",
        result.sorted_new, result.persons, "dowiązania twarde" if result.hardlinks else "kopie plików",
    )
    return result
