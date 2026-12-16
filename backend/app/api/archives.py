from __future__ import annotations

import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Archive, ArchiveStatus, Photo, PhotoStatus
from ..schemas import ArchiveCreate, ArchiveDetail, ArchiveOut, EnqueueResult, RejectedPath
from ..worker.pipeline import Pipeline
from .deps import get_pipeline, get_session, get_settings
from .imports import is_within_import_dirs

router = APIRouter(prefix="/archives", tags=["archives"])


def _validate_zip(raw: str, settings: Settings) -> tuple[Path | None, str | None]:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        return None, "Ścieżka musi być absolutna"
    # Przed sprawdzeniem istnienia – nie zdradzamy, czy plik spoza katalogów importu istnieje.
    if not is_within_import_dirs(path.resolve(), settings):
        return None, "Ścieżka jest poza katalogami importu (PHOTOAI_IMPORT_DIRS)"
    try:
        path = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return None, "Plik nie istnieje"
    if not path.is_file():
        return None, "To nie jest plik"
    if not zipfile.is_zipfile(path):
        return None, "To nie jest poprawne archiwum ZIP"
    return path, None


@router.post("", response_model=EnqueueResult, status_code=status.HTTP_202_ACCEPTED)
def enqueue_archives(
    body: ArchiveCreate,
    session: Session = Depends(get_session),
    pipeline: Pipeline = Depends(get_pipeline),
    settings: Settings = Depends(get_settings),
) -> EnqueueResult:
    """Dodaje archiwa ZIP do kolejki przetwarzania."""
    queued: list[Archive] = []
    rejected: list[RejectedPath] = []
    seen: set[str] = set()
    for raw in body.paths:
        path, reason = _validate_zip(raw, settings)
        if path is None:
            rejected.append(RejectedPath(path=raw, reason=reason or "Błąd"))
            continue
        key = str(path)
        existing = session.scalar(select(Archive).where(Archive.path == key))
        if key in seen or existing is not None:
            state = f" (status {existing.status.value}, id {existing.id})" if existing else ""
            rejected.append(RejectedPath(path=raw, reason=f"Archiwum jest już zarejestrowane{state}"))
            continue
        seen.add(key)
        archive = Archive(path=key, status=ArchiveStatus.PENDING)
        session.add(archive)
        queued.append(archive)
    session.commit()
    if queued:
        pipeline.notify("ingest")
    return EnqueueResult(queued=[ArchiveOut.model_validate(a) for a in queued], rejected=rejected)


@router.get("", response_model=list[ArchiveOut])
def list_archives(
    status_filter: ArchiveStatus | None = Query(None, alias="status"),
    session: Session = Depends(get_session),
):
    query = select(Archive).order_by(Archive.id)
    if status_filter is not None:
        query = query.where(Archive.status == status_filter)
    return session.scalars(query).all()


def _get_or_404(session: Session, archive_id: int) -> Archive:
    archive = session.get(Archive, archive_id)
    if archive is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Archiwum nie istnieje")
    return archive


@router.get("/{archive_id}", response_model=ArchiveDetail)
def get_archive(archive_id: int, session: Session = Depends(get_session)) -> ArchiveDetail:
    archive = _get_or_404(session, archive_id)
    counts = dict(
        session.execute(
            select(Photo.status, func.count()).where(Photo.archive_id == archive_id).group_by(Photo.status)
        ).all()
    )
    return ArchiveDetail(
        **ArchiveOut.model_validate(archive).model_dump(),
        photos_by_status={s: counts.get(s, 0) for s in PhotoStatus},
    )


@router.post("/{archive_id}/retry", response_model=ArchiveOut, status_code=status.HTTP_202_ACCEPTED)
def retry_archive(
    archive_id: int,
    session: Session = Depends(get_session),
    pipeline: Pipeline = Depends(get_pipeline),
):
    """Ponownie kolejkuje archiwum, którego przetwarzanie się nie powiodło."""
    archive = _get_or_404(session, archive_id)
    if archive.status != ArchiveStatus.FAILED:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Można ponowić tylko FAILED (jest {archive.status.value})")
    archive.status = ArchiveStatus.PENDING
    archive.error = None
    session.commit()
    pipeline.notify("ingest")
    return archive
