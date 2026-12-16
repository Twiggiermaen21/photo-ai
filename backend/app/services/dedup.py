"""Wykrywanie duplikatów: dokładnych (SHA-256) i wizualnych (pHash, odległość Hamminga)."""
from __future__ import annotations

import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import DuplicateKind, Photo, PhotoStatus
from .extractor import unique_path
from .imaging import phash_distance

HASH_BITS = 64


@dataclass(frozen=True)
class NearMatch:
    photo_id: int
    distance: int


class DuplicateIndex:
    """Indeks w pamięci dla zdjęć "kanonicznych" (wszystko poza DUPLICATE).

    Wyszukiwanie po pHash używa zasady szufladkowej: hash dzielimy na
    (threshold + 1) rozłącznych fragmentów. Jeśli dwa hashe różnią się na
    <= threshold bitach, to co najmniej jeden fragment jest identyczny – więc
    dokładną odległość liczymy tylko dla kandydatów z tym samym fragmentem,
    zamiast porównywać z całą bazą.
    """

    def __init__(self, threshold: int):
        self.threshold = threshold
        n = threshold + 1
        base, extra = divmod(HASH_BITS, n)
        self._chunks: list[tuple[int, int]] = []  # (przesunięcie, maska)
        shift = 0
        for i in range(n):
            width = base + (1 if i < extra else 0)
            self._chunks.append((shift, (1 << width) - 1))
            shift += width
        self._by_sha: dict[str, int] = {}
        self._phash: dict[int, int] = {}
        self._buckets: list[dict[int, set[int]]] = [{} for _ in self._chunks]

    def __len__(self) -> int:
        return len(self._by_sha)

    def _keys(self, value: int):
        for i, (shift, mask) in enumerate(self._chunks):
            yield i, (value >> shift) & mask

    def add(self, photo_id: int, sha256: str, phash: Optional[str]) -> None:
        self._by_sha.setdefault(sha256, photo_id)
        if phash:
            value = int(phash, 16)
            self._phash[photo_id] = value
            for i, key in self._keys(value):
                self._buckets[i].setdefault(key, set()).add(photo_id)

    def remove(self, photo_id: int, sha256: str) -> None:
        if self._by_sha.get(sha256) == photo_id:
            del self._by_sha[sha256]
        value = self._phash.pop(photo_id, None)
        if value is not None:
            for i, key in self._keys(value):
                bucket = self._buckets[i].get(key)
                if bucket:
                    bucket.discard(photo_id)

    def find_exact(self, sha256: str) -> Optional[int]:
        return self._by_sha.get(sha256)

    def find_near(self, phash: str, exclude: Optional[int] = None) -> Optional[NearMatch]:
        value = int(phash, 16)
        candidates: set[int] = set()
        for i, key in self._keys(value):
            candidates |= self._buckets[i].get(key, set())
        candidates.discard(exclude)  # type: ignore[arg-type]
        best: Optional[NearMatch] = None
        for pid in candidates:
            d = bin(value ^ self._phash[pid]).count("1")
            if d <= self.threshold and (best is None or (d, pid) < (best.distance, best.photo_id)):
                best = NearMatch(pid, d)
        return best

    @classmethod
    def from_db(cls, session: Session, threshold: int, exclude: Iterable[int] = ()) -> "DuplicateIndex":
        index = cls(threshold)
        rows = session.execute(
            select(Photo.id, Photo.sha256, Photo.phash)
            .where(Photo.status != PhotoStatus.DUPLICATE, Photo.id.not_in(list(exclude)))
            .order_by(Photo.id)
        )
        for pid, sha, ph in rows:
            index.add(pid, sha, ph)
        return index


def quality_key(p: Photo) -> tuple:
    """Która wersja zdjęcia jest "lepsza": więcej pikseli, ma datę EXIF, większy plik."""
    return (p.pixels, p.taken_at is not None, p.file_size)


class Deduplicator:
    """Klasyfikuje nowo dodane zdjęcie i przenosi duplikaty do katalogu `duplicates`."""

    def __init__(self, index: DuplicateIndex, extracted_root: Path, duplicates_root: Path):
        self.index = index
        self.extracted_root = extracted_root.resolve()
        self.duplicates_root = duplicates_root.resolve()

    # --- operacje na plikach -------------------------------------------------
    def _move_aside(self, photo: Photo) -> None:
        rel = Path(photo.extracted_path).resolve().relative_to(self.extracted_root)
        target = unique_path(self.duplicates_root / rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(photo.current_path, target)
        photo.current_path = str(target)

    def restore(self, photo: Photo) -> None:
        """Przywraca duplikat do roli zdjęcia kanonicznego (plik wraca do `extracted`)."""
        if Path(photo.current_path) != Path(photo.extracted_path) and Path(photo.current_path).exists():
            target = Path(photo.extracted_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(photo.current_path, target)
        photo.current_path = photo.extracted_path
        photo.status = PhotoStatus.NEW
        photo.duplicate_of_id = None
        photo.duplicate_kind = None
        photo.phash_distance = None

    def _mark_duplicate(self, photo: Photo, original_id: int, kind: DuplicateKind, distance: int) -> None:
        photo.status = PhotoStatus.DUPLICATE
        photo.duplicate_of_id = original_id
        photo.duplicate_kind = kind
        photo.phash_distance = distance
        self._move_aside(photo)

    # --- klasyfikacja --------------------------------------------------------
    def classify(self, session: Session, photo: Photo) -> None:
        """`photo` musi mieć już nadane id (session.flush())."""
        exact_id = self.index.find_exact(photo.sha256)
        if exact_id is not None:
            self._mark_duplicate(photo, exact_id, DuplicateKind.EXACT, 0)
            return

        if photo.phash:
            match = self.index.find_near(photo.phash)
            if match is not None:
                existing = session.get(Photo, match.photo_id)
                # Zamiana ról tylko, gdy istniejące zdjęcie nie weszło jeszcze w dalsze etapy.
                if existing.status == PhotoStatus.NEW and quality_key(photo) > quality_key(existing):
                    self._promote(session, photo, existing, match.distance)
                else:
                    self._mark_duplicate(photo, existing.id, DuplicateKind.NEAR, match.distance)
                return

        self.index.add(photo.id, photo.sha256, photo.phash)

    def _promote(self, session: Session, winner: Photo, loser: Photo, distance: int) -> None:
        """Nowe zdjęcie jest lepszą wersją istniejącego: zamieniamy role."""
        self.index.remove(loser.id, loser.sha256)
        self.index.add(winner.id, winner.sha256, winner.phash)
        self._mark_duplicate(loser, winner.id, DuplicateKind.NEAR, distance)
        dependents = session.scalars(select(Photo).where(Photo.duplicate_of_id == loser.id, Photo.id != loser.id))
        for dup in dependents:
            dup.duplicate_of_id = winner.id
            if dup.duplicate_kind == DuplicateKind.NEAR and dup.phash and winner.phash:
                dup.phash_distance = phash_distance(dup.phash, winner.phash)
            elif dup.duplicate_kind == DuplicateKind.EXACT:
                # dokładna kopia "przegranego" – względem zwycięzcy to duplikat wizualny
                dup.duplicate_kind = DuplicateKind.NEAR
                dup.phash_distance = distance
