from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .models import ArchiveStatus, DuplicateKind, PhotoStatus


class ArchiveCreate(BaseModel):
    paths: list[str] = Field(min_length=1, description="Absolutne ścieżki do plików .zip na dysku serwera")


class ArchiveOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    @field_validator("skipped_extensions", mode="before")
    @classmethod
    def _none_as_empty(cls, value):  # NULL w wierszach sprzed migracji
        return value or {}

    id: int
    path: str
    status: ArchiveStatus
    error: Optional[str]
    files_total: int
    files_processed: int
    files_skipped: int
    skipped_extensions: dict[str, int]
    created_at: datetime
    started_at: Optional[datetime]
    finished_at: Optional[datetime]


class ArchiveDetail(ArchiveOut):
    photos_by_status: dict[PhotoStatus, int]


class RejectedPath(BaseModel):
    path: str
    reason: str


class EnqueueResult(BaseModel):
    queued: list[ArchiveOut]
    rejected: list[RejectedPath]


class PhotoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    archive_id: int
    status: PhotoStatus
    path_in_archive: str
    extracted_path: str
    current_path: str
    file_size: int
    sha256: str
    phash: Optional[str]
    duplicate_of_id: Optional[int]
    duplicate_kind: Optional[DuplicateKind]
    phash_distance: Optional[int]
    width: Optional[int]
    height: Optional[int]
    taken_at: Optional[datetime]
    file_modified_at: Optional[datetime]
    gps_latitude: Optional[float]
    gps_longitude: Optional[float]
    gps_altitude: Optional[float]
    camera_make: Optional[str]
    camera_model: Optional[str]
    error: Optional[str]
    created_at: datetime
    updated_at: datetime


class PhotoDetail(PhotoOut):
    duplicates: list[PhotoOut]


class PhotoPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[PhotoOut]


class WorkerState(BaseModel):
    running: bool
    current_archive_id: Optional[int]


class StatsOut(BaseModel):
    archives_by_status: dict[ArchiveStatus, int]
    photos_total: int
    photos_by_status: dict[PhotoStatus, int]
    duplicates_by_kind: dict[DuplicateKind, int]
    skipped_extensions: dict[str, int]  # suma ze wszystkich archiwów
    worker: WorkerState
