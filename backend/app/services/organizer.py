"""Segregacja: Posortowane/Rok/Miesiac/Lokalizacja_lub_Kategoria/ + Posortowane/Osoby/Osoba_N/.

Pliki są dowiązaniami twardymi do zdjęć z katalogu roboczego (zero dodatkowego
miejsca na dysku); gdy system plików ich nie obsługuje – kopiami.
"""
from __future__ import annotations

import logging
import os
import shutil
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Face, Person, Photo, PhotoStatus
from .extractor import safe_relative_path, unique_path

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


def organize(session: Session, sorted_root: Path, person_min_photos: int) -> OrganizeResult:
    result = OrganizeResult()
    sorted_root.mkdir(parents=True, exist_ok=True)

    photos = session.scalars(select(Photo).where(Photo.status == PhotoStatus.ANALYZED).order_by(Photo.id)).all()
    for photo in photos:
        if photo.sorted_path and Path(photo.sorted_path).is_file():
            result.already_sorted += 1
            continue
        source = Path(photo.current_path)
        if not source.is_file():
            result.missing_files += 1
            continue
        name = safe_relative_path(Path(photo.path_in_archive).name).name
        destination = unique_path(target_dir(sorted_root, photo) / name)
        result.hardlinks &= link_or_copy(source, destination)
        photo.sorted_path = str(destination)
        result.sorted_new += 1
    session.commit()

    # Osoby: katalog odtwarzany od zera, bo klastry mogą się zmienić między przebiegami.
    persons_root = sorted_root / PERSONS_DIR
    shutil.rmtree(persons_root, ignore_errors=True)
    rows = session.execute(
        select(Face.person_id, Photo.id, Photo.sorted_path)
        .join(Photo, Photo.id == Face.photo_id)
        .where(Face.person_id.is_not(None), Photo.status == PhotoStatus.ANALYZED, Photo.sorted_path.is_not(None))
        .distinct()
    ).all()
    per_person: dict[int, list[Path]] = defaultdict(list)
    for person_id, _photo_id, sorted_path in rows:
        per_person[person_id].append(Path(sorted_path))
    names = {p.id: p.name for p in session.scalars(select(Person))}
    for person_id, files in sorted(per_person.items()):
        if len(files) < person_min_photos:
            continue
        label = names.get(person_id)
        folder = persons_root / (safe_relative_path(label).name if label else f"Osoba_{person_id}")
        for f in files:
            if f.is_file():
                result.hardlinks &= link_or_copy(f, unique_path(folder / f.name))
                result.person_links += 1
        result.persons += 1
    log.info(
        "Segregacja: %s nowych, %s osób, %s",
        result.sorted_new, result.persons, "dowiązania twarde" if result.hardlinks else "kopie plików",
    )
    return result
