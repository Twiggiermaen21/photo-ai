"""Zakładka „Biblioteka”: wszystkie dobre zdjęcia, z możliwością usunięcia wybranych.

To jedyne miejsce, w którym można skasować zdjęcie uznane za dobre – zawsze na wyraźne
żądanie (confirm=true) i tylko dla zdjęć z biblioteki. Oryginalne ZIP-y zostają nietknięte.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from sqlalchemy import extract, func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Photo, PhotoStatus
from ..schemas import LibraryDeleteResult, LibraryOut, LibraryYear, ReviewDelete, ReviewFailure
from ..services.deletion import delete_photos
from .deps import get_session, get_settings

log = logging.getLogger(__name__)
router = APIRouter(prefix="/library", tags=["library"])

LIBRARY_STATUSES = (PhotoStatus.PHOTO, PhotoStatus.KEPT, PhotoStatus.ANALYZED)


@router.get("", response_model=LibraryOut)
def library(session: Session = Depends(get_session)) -> LibraryOut:
    """Liczba zdjęć w bibliotece wg roku (do filtra)."""
    year = extract("year", Photo.taken_at)
    rows = session.execute(
        select(year, func.count()).where(Photo.status.in_(LIBRARY_STATUSES)).group_by(year)
    ).all()
    years = [LibraryYear(year=int(y) if y is not None else None, photos=n) for y, n in rows]
    years.sort(key=lambda y: (y.year is None, -(y.year or 0)))
    return LibraryOut(total=sum(y.photos for y in years), years=years)


@router.post("/delete", response_model=LibraryDeleteResult)
def delete_from_library(
    body: ReviewDelete,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> LibraryDeleteResult:
    """Trwale usuwa wybrane zdjęcia z folderu wyników: Zdjecia/, Posortowane/ i foldery osób."""
    photos = list(session.scalars(select(Photo).where(Photo.id.in_(body.ids), Photo.status.in_(LIBRARY_STATUSES))))
    outcome = delete_photos(session, photos, settings)
    deleted_ids = [p.id for p in outcome.deleted]
    duplicates_left = (
        session.scalar(
            select(func.count())
            .select_from(Photo)
            .where(Photo.duplicate_of_id.in_(deleted_ids), Photo.status == PhotoStatus.DUPLICATE)
        )
        if deleted_ids
        else 0
    ) or 0
    log.info("Biblioteka: usunięto %s zdjęć (%s błędów)", len(deleted_ids), len(outcome.failed))
    return LibraryDeleteResult(
        changed=len(deleted_ids),
        skipped=len(body.ids) - len(photos),
        failed=[ReviewFailure(id=pid, reason=reason) for pid, reason in outcome.failed],
        duplicates_left=duplicates_left,
    )
