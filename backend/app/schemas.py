from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .models import ArchiveStatus, Category, DuplicateKind, PhotoStatus


class ArchiveCreate(BaseModel):
    paths: list[str] = Field(min_length=1, description="Absolutne ścieżki do plików .zip na dysku serwera")
    output_dir: Optional[str] = Field(
        None,
        description="Folder pomocniczy na wyniki (Zdjecia, Kosz, Powtorzenia, ...). "
        "Domyślnie <katalog ZIP-a>/PhotoAI.",
    )


class ArchiveOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    @field_validator("skipped_extensions", mode="before")
    @classmethod
    def _none_as_empty(cls, value):  # NULL w wierszach sprzed migracji
        return value or {}

    id: int
    path: str
    output_dir: Optional[str]
    label: Optional[str]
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
    # Etap 2
    category: Optional[Category]
    category_confidence: Optional[float]
    category_reason: Optional[str]
    triaged_at: Optional[datetime]
    triage_attempts: int
    ai_error: Optional[str]
    # Etap 3
    scene: Optional[str]
    scene_description: Optional[str]
    location_name: Optional[str]
    faces_count: Optional[int]
    analyzed_at: Optional[datetime]
    # Poczekalnia / segregacja
    kept_by_user: bool
    deleted_at: Optional[datetime]
    sorted_path: Optional[str]
    created_at: datetime
    updated_at: datetime


class FaceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    person_id: Optional[int]
    x1: float
    y1: float
    x2: float
    y2: float
    det_score: float


class PhotoDetail(PhotoOut):
    duplicates: list[PhotoOut]
    faces: list[FaceOut]


class PhotoPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[PhotoOut]


class StatsOut(BaseModel):
    archives_by_status: dict[ArchiveStatus, int]
    photos_total: int
    photos_by_status: dict[PhotoStatus, int]
    duplicates_by_kind: dict[DuplicateKind, int]
    categories: dict[Category, int]     # wynik triage (wszystkie sklasyfikowane, także później usunięte)
    unreadable: int                     # NEW z błędem odczytu – nie trafią do AI
    triage_failed: int                  # model kilka razy zwrócił niepoprawny JSON
    persons: int
    faces: int
    skipped_extensions: dict[str, int]  # suma ze wszystkich archiwów


class StageOut(BaseModel):
    name: Literal["ingest", "triage", "analysis", "recheck", "videos"]
    enabled: bool
    running: bool
    current: Optional[str]          # aktualnie przetwarzany plik
    queue: int                      # ile czeka (archiwa dla Etapu 1, zdjęcia dla 2 i 3)
    done_last_5_min: int
    per_minute: float
    last_error: Optional[str]
    offline_until: Optional[datetime]  # UTC; serwer AI niedostępny – etap czeka


class IngestProgress(BaseModel):
    archive_id: int
    name: str
    processed: int
    total: int


class AIEndpointOut(BaseModel):
    base_url: str
    model: str
    json_schema: bool


class FacesState(BaseModel):
    enabled: bool
    available: bool
    reason: Optional[str]
    url: Optional[str] = None  # serwer twarzy (face-server) w LAN


class PipelineOut(BaseModel):
    paused: bool
    stages: list[StageOut]
    ingest_progress: Optional[IngestProgress]
    triage_ai: AIEndpointOut
    analysis_ai: AIEndpointOut
    faces: FacesState
    output_dirs: list[str]  # foldery pomocnicze wszystkich archiwów
    output_dir: Optional[str]  # PHOTOAI_OUTPUT_DIR z .env; None = folder PhotoAI obok ZIP-ów


class OrganizeOut(BaseModel):
    sorted_new: int
    already_sorted: int
    missing_files: int
    persons: int
    person_links: int
    hardlinks: bool
    sorted_dirs: list[str]


class ClusterOut(BaseModel):
    faces: int
    persons: int
    unassigned: int


class PersonOut(BaseModel):
    id: int
    name: Optional[str]
    folder_name: str
    faces: int
    photos: int
    sample_photo_ids: list[int]


class PersonUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=80)


ReviewFilter = Literal["all", "SCREENSHOT_CHAT", "DOCUMENT_NOTE", "MEME_OTHER", "DUPLICATE", "UNREADABLE", "RECHECK"]


class ReviewIds(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=20000)


class ReviewDelete(ReviewIds):
    confirm: Literal[True] = Field(description="Musi być true – usunięcie plików jest nieodwracalne")


class ReviewFailure(BaseModel):
    id: int
    reason: str


class ReviewResult(BaseModel):
    changed: int
    skipped: int  # zdjęcia w innym statusie niż dozwolony (np. już zachowane)
    failed: list[ReviewFailure]


class DuplicateGroup(BaseModel):
    original: PhotoOut
    duplicates: list[PhotoOut]


class DuplicateGroupPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[DuplicateGroup]


class ImportCandidate(BaseModel):
    path: str
    name: str  # ścieżka względem katalogu importu
    size: int
    modified_at: datetime
    archive_id: Optional[int]
    archive_status: Optional[ArchiveStatus]


class BrowseEntry(BaseModel):
    name: str
    path: str


class BrowsePlace(BaseModel):
    """Katalog, z którego wolno brać ZIP-y (Ustawienia → Katalogi z archiwami ZIP)."""
    path: str                    # ścieżka dla programu (w Dockerze /mnt/zdjecia/...)
    host_path: str               # ta sama ścieżka, jak widać ją na komputerze
    available: bool              # katalog istnieje i da się go odczytać (np. podłączony dysk USB)
    zips: Optional[int]          # ile ZIP-ów leży bezpośrednio w nim


class BrowseOut(BaseModel):
    path: Optional[str]          # None = lista katalogów startowych
    parent: Optional[str]        # None = wyżej nie wolno
    roots: list[str]
    dirs: list[BrowseEntry]
    zips: list[ImportCandidate]
    helper_dir: Optional[str]    # gdzie trafią wyniki ZIP-ów z tego katalogu
    places: list[BrowsePlace] = []
    path_host: Optional[str] = None        # path, jak widać ją na komputerze
    helper_dir_host: Optional[str] = None  # helper_dir, jak widać go na komputerze


class PrintItem(BaseModel):
    id: int
    copies: int = Field(1, ge=1, le=50)


class PrintRequest(BaseModel):
    items: list[PrintItem] = Field(min_length=1, max_length=1000)
    format: Literal["10x15", "9x13", "13x18"] = "10x15"
    fit: Literal["fill", "fit"] = Field("fill", description="fill = przytnij do formatu, fit = całe zdjęcie z białym marginesem")
    cut_marks: bool = True


class PrintFormat(BaseModel):
    key: str
    label: str
    paper: tuple[float, float]  # mm
    cell_w: float  # mm, komórka już obrócona tak, jak leży na kartce
    cell_h: float
    cols: int
    rows: int
    per_page: int
    origin_x: float
    origin_y: float


class VideoOut(BaseModel):
    id: int
    archive_id: int
    archive_name: str
    name: str
    path_in_archive: str
    folder: Optional[str]        # gdzie leży w Filmy/, np. Posortowane/2019/07/krakow
    sorted_path: Optional[str]   # pełna ścieżka (jak na komputerze, także w Dockerze)
    file_size: int
    taken_at: Optional[datetime]
    date_source: Optional[str]
    location_name: Optional[str]
    gps_latitude: Optional[float]
    gps_longitude: Optional[float]
    duration_s: Optional[float]
    width: Optional[int]
    height: Optional[int]
    duplicate_of_id: Optional[int]
    duplicate_of_name: Optional[str]
    error: Optional[str]


class VideoPage(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[VideoOut]


class VideoArchiveError(BaseModel):
    archive_id: int
    name: str
    error: str


class VideoSummary(BaseModel):
    enabled: bool
    timezone: str
    archives_done: int       # rozpakowane archiwa
    archives_scanned: int    # z nich przeszukane pod kątem filmów
    archives_waiting: int
    videos: int              # filmy wypakowane (bez powtórzeń)
    duplicates: int          # pominięte, bo identyczny film już jest
    with_date: int
    with_place: int
    without_date: int
    total_bytes: int
    moved: int               # dysk bez dowiązań twardych: film tylko w Posortowane
    folders: list[str]       # foldery Filmy/ (jak na komputerze)
    errors: list[VideoArchiveError]


class LibraryYear(BaseModel):
    year: Optional[int]  # None = zdjęcia bez daty
    photos: int


class LibraryOut(BaseModel):
    total: int
    years: list[LibraryYear]


class LibraryDeleteResult(ReviewResult):
    # powtórzenia usuniętych zdjęć zostają w poczekalni (zakładka 2) – UI o nich mówi
    duplicates_left: int


class FinishFolder(BaseModel):
    name: str
    files: int
    bytes: int


class FinishPlanOut(BaseModel):
    roots: list[str]              # foldery wyników (jak na komputerze)
    folders: list[FinishFolder]
    photos_ready: int
    photos_ready_frees: int
    photos_unsorted: int
    videos_ready: int
    videos_ready_frees: int
    thumbnails_files: int
    thumbnails_bytes: int
    review_waiting: int
    pending: int
    busy: Optional[str]           # co jeszcze pracuje – sprzątanie trzeba odłożyć


class FinishRequest(BaseModel):
    photos: bool = False
    videos: bool = False
    thumbnails: bool = False
    confirm: Literal[True] = Field(description="Musi być true – usunięcia kopii roboczych nie da się cofnąć")


class FinishResultOut(BaseModel):
    photos: int
    videos: int
    thumbnails: int
    freed_bytes: int
    failed: list[str]
