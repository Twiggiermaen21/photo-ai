"""Poczekalnia do usunięcia: przegląd, "Zachowaj" i trwałe usunięcie plików."""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Category, Photo, PhotoStatus, utcnow
from ..schemas import PhotoOut, PhotoPage, ReviewDelete, ReviewFailure, ReviewFilter, ReviewIds, ReviewResult
from ..services.layout import relocate
from ..services.thumbnails import THUMBNAIL_SIZES, thumbnail_path
from ..worker.pipeline import Pipeline
from .deps import get_pipeline, get_session, get_settings

log = logging.getLogger(__name__)
router = APIRouter(prefix="/review", tags=["review"])

FILTERS: tuple[str, ...] = ("all", "SCREENSHOT_CHAT", "DOCUMENT_NOTE", "MEME_OTHER", "DUPLICATE", "UNREADABLE", "RECHECK")
KEEPABLE = (PhotoStatus.TRASH_CANDIDATE, PhotoStatus.DUPLICATE)


def _unreadable():
    return and_(Photo.status == PhotoStatus.NEW, Photo.error.is_not(None))


def _condition(name: str):
    if name == "all":
        return Photo.status.in_(KEEPABLE)
    if name == "DUPLICATE":
        return Photo.status == PhotoStatus.DUPLICATE
    if name == "UNREADABLE":
        return _unreadable()
    if name == "RECHECK":  # znalezione w drugim przeglądzie (zakładka 4)
        return and_(Photo.status == PhotoStatus.TRASH_CANDIDATE, Photo.recheck_flagged.is_(True))
    return and_(Photo.status == PhotoStatus.TRASH_CANDIDATE, Photo.category == Category(name))


def _deletable():
    """Usunąć można tylko pliki z poczekalni – nigdy zdjęcia zakwalifikowane jako dobre."""
    return or_(Photo.status.in_(KEEPABLE), _unreadable())


@router.get("", response_model=PhotoPage)
def list_review(
    filter: ReviewFilter = "all",
    limit: int = Query(120, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
) -> PhotoPage:
    cond = _condition(filter)
    total = session.scalar(select(func.count()).select_from(Photo).where(cond)) or 0
    items = session.scalars(select(Photo).where(cond).order_by(Photo.id).limit(limit).offset(offset)).all()
    return PhotoPage(total=total, limit=limit, offset=offset, items=[PhotoOut.model_validate(p) for p in items])


@router.get("/counts")
def review_counts(session: Session = Depends(get_session)) -> dict[str, int]:
    return {
        name: session.scalar(select(func.count()).select_from(Photo).where(_condition(name))) or 0
        for name in FILTERS
    }


@router.get("/ids")
def review_ids(filter: ReviewFilter = "all", session: Session = Depends(get_session)) -> dict[str, list[int]]:
    """Wszystkie ID w filtrze – do "Zaznacz wszystkie"."""
    return {"ids": list(session.scalars(select(Photo.id).where(_condition(filter)).order_by(Photo.id)))}


@router.post("/keep", response_model=ReviewResult)
def keep(
    body: ReviewIds,
    session: Session = Depends(get_session),
    pipeline: Pipeline = Depends(get_pipeline),
    settings: Settings = Depends(get_settings),
):
    """"Zachowaj": KEPT, plik wraca do Zdjecia/ i idzie do Etapu 3 (twarze, sceneria, segregacja)."""
    photos = session.scalars(select(Photo).where(Photo.id.in_(body.ids))).all()
    changed = 0
    failed: list[ReviewFailure] = []
    for photo in photos:
        if photo.status not in KEEPABLE:
            continue
        photo.status = PhotoStatus.KEPT
        photo.kept_by_user = True
        try:
            relocate(photo, photo.archive, settings)
        except OSError as exc:
            failed.append(ReviewFailure(id=photo.id, reason=f"Nie można przenieść pliku: {exc}"))
        session.commit()
        changed += 1
    if changed:
        pipeline.notify("analysis")
    return ReviewResult(changed=changed, skipped=len(body.ids) - changed, failed=failed)


@router.post("/delete", response_model=ReviewResult)
def delete_permanently(
    body: ReviewDelete,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    """Trwale kasuje pliki z katalogu roboczego. Oryginalne archiwa ZIP pozostają nietknięte."""
    photos = session.scalars(select(Photo).where(Photo.id.in_(body.ids), _deletable())).all()
    failed: list[ReviewFailure] = []
    deleted: list[Photo] = []
    for photo in photos:
        try:
            Path(photo.current_path).unlink(missing_ok=True)
        except OSError as exc:
            failed.append(ReviewFailure(id=photo.id, reason=f"{type(exc).__name__}: {exc}"))
            continue
        photo.status = PhotoStatus.DELETED
        photo.deleted_at = utcnow()
        deleted.append(photo)
    session.commit()

    # Podglądy usuniętych plików też znikają, o ile żadne inne zdjęcie nie ma tej samej treści.
    for photo in deleted:
        still_used = session.scalar(
            select(func.count())
            .select_from(Photo)
            .where(Photo.sha256 == photo.sha256, Photo.status != PhotoStatus.DELETED)
        )
        if not still_used:
            for size in THUMBNAIL_SIZES:
                thumbnail_path(settings.thumbnails_dir, photo.sha256, size).unlink(missing_ok=True)

    log.info("Poczekalnia: usunięto %s plików (%s błędów)", len(deleted), len(failed))
    return ReviewResult(changed=len(deleted), skipped=len(body.ids) - len(photos), failed=failed)
