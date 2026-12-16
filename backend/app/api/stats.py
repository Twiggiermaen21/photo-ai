from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Archive, ArchiveStatus, Category, DuplicateKind, Face, Person, Photo, PhotoStatus
from ..schemas import StatsOut
from ..worker.triage import triage_queue_filter
from .deps import get_session, get_settings

router = APIRouter(tags=["stats"])
# Healthcheck bez tokenu – nie ujawnia żadnych danych.
public_router = APIRouter(tags=["stats"])


@router.get("/stats", response_model=StatsOut)
def get_stats(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)) -> StatsOut:
    """Stan bazy: liczność archiwów i zdjęć wg statusu, kategorii i osób."""
    archives = dict(session.execute(select(Archive.status, func.count()).group_by(Archive.status)).all())
    photos = dict(session.execute(select(Photo.status, func.count()).group_by(Photo.status)).all())
    kinds = dict(
        session.execute(
            select(Photo.duplicate_kind, func.count())
            .where(Photo.status == PhotoStatus.DUPLICATE)
            .group_by(Photo.duplicate_kind)
        ).all()
    )
    categories = dict(
        session.execute(
            select(Photo.category, func.count()).where(Photo.category.is_not(None)).group_by(Photo.category)
        ).all()
    )
    unreadable = session.scalar(
        select(func.count()).select_from(Photo).where(Photo.status == PhotoStatus.NEW, Photo.error.is_not(None))
    )
    triage_failed = session.scalar(
        select(func.count())
        .select_from(Photo)
        .where(*triage_queue_filter(), Photo.triage_attempts >= settings.triage_max_attempts)
    )
    skipped: Counter[str] = Counter()
    for (per_archive,) in session.execute(select(Archive.skipped_extensions)):
        skipped.update(per_archive or {})
    return StatsOut(
        archives_by_status={s: archives.get(s, 0) for s in ArchiveStatus},
        photos_total=sum(photos.values()),
        photos_by_status={s: photos.get(s, 0) for s in PhotoStatus},
        duplicates_by_kind={k: kinds.get(k, 0) for k in DuplicateKind},
        categories={c: categories.get(c, 0) for c in Category},
        unreadable=unreadable or 0,
        triage_failed=triage_failed or 0,
        persons=session.scalar(select(func.count()).select_from(Person)) or 0,
        faces=session.scalar(select(func.count()).select_from(Face)) or 0,
        skipped_extensions=dict(skipped.most_common()),
    )


@public_router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
