from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Archive, ArchiveStatus, DuplicateKind, Photo, PhotoStatus
from ..schemas import StatsOut, WorkerState
from ..worker.ingest import IngestWorker
from .deps import get_session, get_worker

router = APIRouter(tags=["stats"])
# Healthcheck bez tokenu – nie ujawnia żadnych danych.
public_router = APIRouter(tags=["stats"])


@router.get("/stats", response_model=StatsOut)
def get_stats(session: Session = Depends(get_session), worker: IngestWorker = Depends(get_worker)) -> StatsOut:
    """Stan bazy: liczność archiwów i zdjęć wg statusu oraz stan workera."""
    archives = dict(session.execute(select(Archive.status, func.count()).group_by(Archive.status)).all())
    photos = dict(session.execute(select(Photo.status, func.count()).group_by(Photo.status)).all())
    kinds = dict(
        session.execute(
            select(Photo.duplicate_kind, func.count())
            .where(Photo.status == PhotoStatus.DUPLICATE)
            .group_by(Photo.duplicate_kind)
        ).all()
    )
    skipped: Counter[str] = Counter()
    for (per_archive,) in session.execute(select(Archive.skipped_extensions)):
        skipped.update(per_archive or {})
    return StatsOut(
        archives_by_status={s: archives.get(s, 0) for s in ArchiveStatus},
        photos_total=sum(photos.values()),
        photos_by_status={s: photos.get(s, 0) for s in PhotoStatus},
        duplicates_by_kind={k: kinds.get(k, 0) for k in DuplicateKind},
        skipped_extensions=dict(skipped.most_common()),
        worker=WorkerState(running=worker.running, current_archive_id=worker.current_archive_id),
    )


@public_router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
