"""Sprzątanie na koniec: usuwa kopie robocze (Zdjecia/, Filmy/Wszystkie/) i podglądy, gdy wszystko
jest już w Posortowane/. Zawsze na wyraźne żądanie (confirm=true) i tylko, gdy program nie pracuje."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Archive, Photo
from ..schemas import FinishFolder, FinishPlanOut, FinishRequest, FinishResultOut
from ..services import finish
from ..settings_registry import to_host
from ..worker.pipeline import Pipeline
from ..worker.recheck import recheck_queue_filter
from ..worker.videos import videos_queue_filter
from .deps import get_pipeline, get_session, get_settings

router = APIRouter(prefix="/finish", tags=["finish"])

STAGE_LABELS = {
    "ingest": "rozpakowanie",
    "triage": "odsiew",
    "analysis": "analiza miejsc i twarzy",
    "recheck": "drugi przegląd",
    "videos": "szukanie filmów",
}


def _busy(session: Session, pipeline: Pipeline) -> str | None:
    for name, stage in pipeline.stages.items():
        if stage.busy:
            return STAGE_LABELS.get(name, name)
    if session.scalar(select(func.count()).select_from(Photo).where(*recheck_queue_filter())):
        return STAGE_LABELS["recheck"]
    if pipeline.videos.enabled and session.scalar(select(func.count()).select_from(Archive).where(*videos_queue_filter())):
        return STAGE_LABELS["videos"]
    return None


@router.get("", response_model=FinishPlanOut)
def plan(
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    pipeline: Pipeline = Depends(get_pipeline),
) -> FinishPlanOut:
    p = finish.make_plan(session, settings)
    return FinishPlanOut(
        roots=[to_host(str(r)) for r in p.roots],
        folders=[FinishFolder(name=f.name, files=f.files, bytes=f.bytes) for f in p.folders],
        photos_ready=p.photos_ready,
        photos_ready_frees=p.photos_ready_frees,
        photos_unsorted=p.photos_unsorted,
        videos_ready=p.videos_ready,
        videos_ready_frees=p.videos_ready_frees,
        thumbnails_files=p.thumbnails_files,
        thumbnails_bytes=p.thumbnails_bytes,
        review_waiting=p.review_waiting,
        pending=p.pending,
        busy=_busy(session, pipeline),
    )


@router.post("", response_model=FinishResultOut)
def run(
    body: FinishRequest,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    pipeline: Pipeline = Depends(get_pipeline),
) -> FinishResultOut:
    busy = _busy(session, pipeline)
    if busy:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Program jeszcze pracuje ({busy}). Posprzątaj, gdy skończy.")
    r = finish.run(session, settings, photos=body.photos, videos=body.videos, thumbnails=body.thumbnails)
    return FinishResultOut(photos=r.photos, videos=r.videos, thumbnails=r.thumbnails, freed_bytes=r.freed_bytes, failed=r.failed[:50])
