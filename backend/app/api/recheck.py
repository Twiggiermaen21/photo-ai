"""Zakładka 4 – drugi przegląd dobrych zdjęć w poszukiwaniu śmieci."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Photo, PhotoStatus
from ..worker.pipeline import Pipeline
from ..worker.recheck import recheck_eligible, recheck_queue_filter
from .deps import get_pipeline, get_session, get_settings

router = APIRouter(prefix="/recheck", tags=["recheck"])


class RecheckStart(BaseModel):
    only_unchecked: bool = True  # False = sprawdź jeszcze raz także zdjęcia już sprawdzone


def _count(session: Session, *where) -> int:
    return session.scalar(select(func.count()).select_from(Photo).where(*where)) or 0


@router.get("")
def summary(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)) -> dict:
    """Ile dobrych zdjęć jest do sprawdzenia, ile sprawdzono i ile śmieci znaleziono."""
    return {
        "eligible": _count(session, *recheck_eligible()),
        "unchecked": _count(session, *recheck_eligible(), Photo.rechecked_at.is_(None)),
        "pending": _count(session, *recheck_queue_filter()),
        "checked": _count(session, Photo.rechecked_at.is_not(None)),
        "flagged_total": _count(session, Photo.recheck_flagged.is_(True)),
        # nadal w poczekalni (nie zachowane i nie usunięte)
        "flagged_waiting": _count(session, Photo.recheck_flagged.is_(True), Photo.status == PhotoStatus.TRASH_CANDIDATE),
        "flagged_deleted": _count(session, Photo.recheck_flagged.is_(True), Photo.status == PhotoStatus.DELETED),
        "min_confidence": settings.recheck_min_confidence,
        "model": settings.analysis.model,
    }


@router.post("/start")
def start(body: RecheckStart, pipeline: Pipeline = Depends(get_pipeline)) -> dict[str, int]:
    """Dodaje dobre zdjęcia do kolejki drugiego przeglądu."""
    return {"queued": pipeline.recheck.enqueue(body.only_unchecked)}


@router.post("/stop")
def stop(pipeline: Pipeline = Depends(get_pipeline)) -> dict[str, int]:
    """Wyjmuje z kolejki zdjęcia, których model jeszcze nie sprawdził."""
    return {"cancelled": pipeline.recheck.cancel()}
