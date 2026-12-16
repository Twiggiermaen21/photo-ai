"""Model danych SQLite (SQLAlchemy 2.0)."""
from __future__ import annotations

import enum
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import JSON, BigInteger, Enum, Float, ForeignKey, Index, Integer, LargeBinary, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class ArchiveStatus(str, enum.Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    DONE = "DONE"
    FAILED = "FAILED"


class PhotoStatus(str, enum.Enum):
    """Cykl życia pliku.

    Etap 1: NEW | DUPLICATE
    Etap 2: NEW -> PHOTO | TRASH_CANDIDATE
    Poczekalnia: TRASH_CANDIDATE | DUPLICATE -> KEPT (do Etapu 3) | DELETED (plik skasowany)
    Etap 3: PHOTO | KEPT -> ANALYZED (gotowe do segregacji)
    """

    NEW = "NEW"                        # unikalne, czeka na triage (Etap 2)
    DUPLICATE = "DUPLICATE"            # odłożone na bok (dokładny lub wizualny duplikat)
    TRASH_CANDIDATE = "TRASH_CANDIDATE"  # VLM: zrzut czatu / dokument / mem – czeka na decyzję
    PHOTO = "PHOTO"                    # VLM: prawdziwe zdjęcie – czeka na Etap 3
    ANALYZED = "ANALYZED"              # po Etapie 3 (twarze, sceneria)
    KEPT = "KEPT"                      # uratowane przez użytkownika – czeka na Etap 3
    DELETED = "DELETED"                # plik skasowany z dysku na prośbę użytkownika


class Category(str, enum.Enum):
    """Wynik klasyfikacji szybkiego modelu VLM (Etap 2)."""

    PHOTO = "PHOTO"
    SCREENSHOT_CHAT = "SCREENSHOT_CHAT"
    DOCUMENT_NOTE = "DOCUMENT_NOTE"
    MEME_OTHER = "MEME_OTHER"


class DuplicateKind(str, enum.Enum):
    EXACT = "EXACT"  # identyczny SHA-256
    NEAR = "NEAR"    # odległość pHash <= próg


def _enum(cls: type[enum.Enum]) -> Enum:
    # native_enum=False -> zwykły VARCHAR (bez CHECK), więc nowe wartości nie wymagają migracji.
    return Enum(cls, native_enum=False, length=20, validate_strings=True)


class Archive(Base):
    __tablename__ = "archives"

    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(String, unique=True)
    # Folder pomocniczy (np. /zdjecia/2019/PhotoAI) i nazwa podfolderu tego archiwum w nim
    output_dir: Mapped[Optional[str]]
    label: Mapped[Optional[str]]
    status: Mapped[ArchiveStatus] = mapped_column(_enum(ArchiveStatus), default=ArchiveStatus.PENDING, index=True)
    error: Mapped[Optional[str]] = mapped_column(Text)

    files_total: Mapped[int] = mapped_column(Integer, default=0)      # zdjęcia w archiwum
    files_processed: Mapped[int] = mapped_column(Integer, default=0)
    files_skipped: Mapped[int] = mapped_column(Integer, default=0)    # pliki nie-graficzne
    # Pominięte pliki wg rozszerzenia, np. {".mp4": 12, ".mov": 3, "<systemowe/ukryte>": 4}
    skipped_extensions: Mapped[Optional[dict[str, int]]] = mapped_column(JSON, default=dict)

    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    started_at: Mapped[Optional[datetime]]
    finished_at: Mapped[Optional[datetime]]
    # Zakładka „Filmy”: kiedy archiwum przeszukano pod kątem filmów (None = czeka) i błąd, jeśli się nie udało
    videos_scanned_at: Mapped[Optional[datetime]] = mapped_column(index=True)
    videos_error: Mapped[Optional[str]] = mapped_column(Text)

    photos: Mapped[list["Photo"]] = relationship(back_populates="archive")


class Photo(Base):
    __tablename__ = "photos"

    id: Mapped[int] = mapped_column(primary_key=True)
    archive_id: Mapped[int] = mapped_column(ForeignKey("archives.id", ondelete="CASCADE"), index=True)

    # Ścieżki
    path_in_archive: Mapped[str] = mapped_column(String)   # nazwa wpisu w ZIP
    extracted_path: Mapped[str] = mapped_column(String)    # gdzie plik został wypakowany
    current_path: Mapped[str] = mapped_column(String)      # gdzie plik leży teraz (np. duplicates/)

    status: Mapped[PhotoStatus] = mapped_column(_enum(PhotoStatus), default=PhotoStatus.NEW, index=True)

    # Hashe
    file_size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    phash: Mapped[Optional[str]] = mapped_column(String(16), index=True)  # 64-bit, hex

    # Duplikaty
    duplicate_of_id: Mapped[Optional[int]] = mapped_column(ForeignKey("photos.id"), index=True)
    duplicate_kind: Mapped[Optional[DuplicateKind]] = mapped_column(_enum(DuplicateKind))
    phash_distance: Mapped[Optional[int]]

    # Metadane obrazu / EXIF
    width: Mapped[Optional[int]]
    height: Mapped[Optional[int]]
    taken_at: Mapped[Optional[datetime]] = mapped_column(index=True)  # EXIF DateTimeOriginal (czas lokalny aparatu)
    file_modified_at: Mapped[Optional[datetime]]                      # data wpisu w ZIP (fallback)
    gps_latitude: Mapped[Optional[float]] = mapped_column(Float)
    gps_longitude: Mapped[Optional[float]] = mapped_column(Float)
    gps_altitude: Mapped[Optional[float]] = mapped_column(Float)
    camera_make: Mapped[Optional[str]]
    camera_model: Mapped[Optional[str]]

    error: Mapped[Optional[str]] = mapped_column(Text)  # np. nieobsługiwany/uszkodzony obraz

    # Etap 2: triage (szybki VLM)
    category: Mapped[Optional[Category]] = mapped_column(_enum(Category), index=True)
    category_confidence: Mapped[Optional[float]] = mapped_column(Float)
    category_reason: Mapped[Optional[str]] = mapped_column(Text)
    triaged_at: Mapped[Optional[datetime]] = mapped_column(index=True)
    triage_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    ai_error: Mapped[Optional[str]] = mapped_column(Text)  # ostatni błąd Etapu 2/3

    # Etap 3: analiza
    scene: Mapped[Optional[str]]           # sceneria wg VLM (tylko gdy brak GPS)
    scene_description: Mapped[Optional[str]] = mapped_column(Text)
    location_name: Mapped[Optional[str]]   # nazwa folderu: miejscowość z GPS albo sceneria
    faces_count: Mapped[Optional[int]]
    analyzed_at: Mapped[Optional[datetime]] = mapped_column(index=True)

    # Drugi przegląd (zakładka 4): dobre zdjęcia jeszcze raz przez model, nastawiony na śmieci
    recheck_state: Mapped[Optional[str]] = mapped_column(String(10), index=True)  # PENDING | DONE
    rechecked_at: Mapped[Optional[datetime]] = mapped_column(index=True)
    recheck_flagged: Mapped[bool] = mapped_column(default=False, server_default="0")

    # Poczekalnia i segregacja
    kept_by_user: Mapped[bool] = mapped_column(default=False, server_default="0")
    deleted_at: Mapped[Optional[datetime]]
    sorted_path: Mapped[Optional[str]]     # plik w Posortowane/Rok/Miesiac/Folder/

    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    archive: Mapped[Archive] = relationship(back_populates="photos")
    duplicate_of: Mapped[Optional["Photo"]] = relationship(remote_side=[id])
    faces: Mapped[list["Face"]] = relationship(back_populates="photo", cascade="all, delete-orphan")

    __table_args__ = (Index("ix_photos_archive_path", "archive_id", "path_in_archive"),)

    @property
    def pixels(self) -> int:
        return (self.width or 0) * (self.height or 0)


class Person(Base):
    """Osoba = klaster twarzy (DBSCAN). ID są stabilne między kolejnymi klasteryzacjami."""

    __tablename__ = "persons"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[Optional[str]]  # opcjonalna nazwa nadana przez użytkownika
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    faces: Mapped[list["Face"]] = relationship(back_populates="person")

    @property
    def folder_name(self) -> str:
        return f"Osoba_{self.id}"


class Face(Base):
    __tablename__ = "faces"

    id: Mapped[int] = mapped_column(primary_key=True)
    photo_id: Mapped[int] = mapped_column(ForeignKey("photos.id", ondelete="CASCADE"), index=True)
    person_id: Mapped[Optional[int]] = mapped_column(ForeignKey("persons.id", ondelete="SET NULL"), index=True)
    # Ramka względna (0..1) – niezależna od rozdzielczości podglądu
    x1: Mapped[float]
    y1: Mapped[float]
    x2: Mapped[float]
    y2: Mapped[float]
    det_score: Mapped[float]
    embedding: Mapped[bytes] = mapped_column(LargeBinary)  # float32[512], znormalizowany (ArcFace)

    photo: Mapped[Photo] = relationship(back_populates="faces")
    person: Mapped[Optional[Person]] = relationship(back_populates="faces")


class AppState(Base):
    """Trwałe przełączniki aplikacji (np. pauza przetwarzania)."""

    __tablename__ = "app_state"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(String)


class SettingOverride(Base):
    """Ustawienie zmienione w aplikacji (strona Ustawienia). Ma pierwszeństwo przed .env."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)   # np. "triage.host"
    value: Mapped[str] = mapped_column(Text)                     # JSON
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class Video(Base):
    """Film z archiwum ZIP: wypakowany do Filmy/Wszystkie i ułożony w Filmy/Posortowane/Rok/Miesiąc/Miejsce."""

    __tablename__ = "videos"

    id: Mapped[int] = mapped_column(primary_key=True)
    archive_id: Mapped[int] = mapped_column(ForeignKey("archives.id", ondelete="CASCADE"), index=True)
    path_in_archive: Mapped[str] = mapped_column(String)
    current_path: Mapped[Optional[str]] = mapped_column(String)   # None: powtórzenie, pliku nie wypakowano
    sorted_path: Mapped[Optional[str]] = mapped_column(String)
    file_size: Mapped[int] = mapped_column(BigInteger, default=0)
    sha256: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    duplicate_of_id: Mapped[Optional[int]] = mapped_column(ForeignKey("videos.id", ondelete="SET NULL"))

    taken_at: Mapped[Optional[datetime]] = mapped_column(index=True)  # czas lokalny
    date_source: Mapped[Optional[str]] = mapped_column(String(12))   # metadata | google | filename
    zip_modified_at: Mapped[Optional[datetime]]
    gps_latitude: Mapped[Optional[float]]
    gps_longitude: Mapped[Optional[float]]
    location_name: Mapped[Optional[str]]
    duration_s: Mapped[Optional[float]]
    width: Mapped[Optional[int]]
    height: Mapped[Optional[int]]
    error: Mapped[Optional[str]] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
