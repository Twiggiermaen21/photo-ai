"""Model danych SQLite (SQLAlchemy 2.0)."""
from __future__ import annotations

import enum
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import JSON, Enum, Float, ForeignKey, Index, Integer, String, Text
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
    NEW = "NEW"                        # unikalne, czeka na kolejne etapy
    DUPLICATE = "DUPLICATE"            # odłożone na bok (dokładny lub wizualny duplikat)
    TRASH_CANDIDATE = "TRASH_CANDIDATE"
    PHOTO_ANALYZED = "PHOTO_ANALYZED"
    DELETED = "DELETED"
    KEPT = "KEPT"


class DuplicateKind(str, enum.Enum):
    EXACT = "EXACT"  # identyczny SHA-256
    NEAR = "NEAR"    # odległość pHash <= próg


def _enum(cls: type[enum.Enum]) -> Enum:
    # native_enum=False -> VARCHAR + CHECK; czytelne wartości w SQLite.
    return Enum(cls, native_enum=False, length=20, validate_strings=True)


class Archive(Base):
    __tablename__ = "archives"

    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(String, unique=True)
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

    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    archive: Mapped[Archive] = relationship(back_populates="photos")
    duplicate_of: Mapped[Optional["Photo"]] = relationship(remote_side=[id])

    __table_args__ = (Index("ix_photos_archive_path", "archive_id", "path_in_archive"),)

    @property
    def pixels(self) -> int:
        return (self.width or 0) * (self.height or 0)
