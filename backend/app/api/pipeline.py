from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..settings_registry import to_host
from ..config import Settings
from ..models import Archive, ArchiveStatus, Photo, PhotoStatus, Video, utcnow
from ..schemas import (
    AIEndpointOut,
    ClusterOut,
    FacesState,
    IngestProgress,
    OrganizeOut,
    PipelineOut,
    StageOut,
)
from ..services.organizer import organize
from ..worker.analysis import ANALYSIS_STATUSES, faces_pending_filter
from ..worker.pipeline import Pipeline
from ..worker.recheck import recheck_queue_filter
from ..worker.triage import triage_queue_filter
from ..worker.videos import videos_queue_filter
from .deps import get_pipeline, get_session, get_settings

router = APIRouter(prefix="/pipeline", tags=["pipeline"])

SPEED_WINDOW_MIN = 5


def _count(session: Session, *conditions) -> int:
    return session.scalar(select(func.count()).select_from(Photo).where(*conditions)) or 0


@router.get("", response_model=PipelineOut)
def pipeline_status(
    session: Session = Depends(get_session),
    pipeline: Pipeline = Depends(get_pipeline),
    settings: Settings = Depends(get_settings),
) -> PipelineOut:
    """Stan na żywo: kolejki, prędkość (zdjęcia/min), bieżący plik i błędy każdego etapu."""
    since = utcnow() - timedelta(minutes=SPEED_WINDOW_MIN)
    queues = {
        "ingest": session.scalar(
            select(func.count())
            .select_from(Archive)
            .where(Archive.status.in_((ArchiveStatus.PENDING, ArchiveStatus.PROCESSING)))
        )
        or 0,
        "triage": _count(session, *triage_queue_filter(), Photo.triage_attempts < settings.triage_max_attempts),
        "analysis": _count(session, Photo.status.in_(ANALYSIS_STATUSES))
        + (_count(session, *faces_pending_filter()) if settings.analysis_enabled and settings.faces_enabled else 0),
        "recheck": _count(session, *recheck_queue_filter()),
        "videos": (session.scalar(select(func.count()).select_from(Archive).where(*videos_queue_filter())) or 0)
        if settings.videos_enabled
        else 0,
    }
    done = {
        "ingest": _count(session, Photo.created_at >= since),
        "triage": _count(session, Photo.triaged_at >= since),
        "analysis": _count(session, Photo.analyzed_at >= since),
        "recheck": _count(session, Photo.rechecked_at >= since),
        "videos": session.scalar(select(func.count()).select_from(Video).where(Video.created_at >= since)) or 0,
    }
    stages = []
    for name, stage in pipeline.stages.items():
        offline = (
            datetime.fromtimestamp(stage.offline_until, tz=timezone.utc).replace(tzinfo=None)
            if stage.offline_until
            else None
        )
        stages.append(
            StageOut(
                name=name,
                enabled=stage.enabled,
                running=stage.running,
                current=stage.current,
                queue=queues[name],
                done_last_5_min=done[name],
                per_minute=round(done[name] / SPEED_WINDOW_MIN, 1),
                last_error=stage.last_error,
                offline_until=offline,
            )
        )

    progress = None
    if pipeline.ingest.current_archive_id is not None:
        archive = session.get(Archive, pipeline.ingest.current_archive_id)
        if archive is not None:
            progress = IngestProgress(
                archive_id=archive.id,
                name=archive.path.replace("\\", "/").rsplit("/", 1)[-1],
                processed=archive.files_processed,
                total=archive.files_total,
            )

    faces = pipeline.analysis.faces
    return PipelineOut(
        paused=pipeline.paused,
        stages=stages,
        ingest_progress=progress,
        triage_ai=AIEndpointOut(
            base_url=settings.triage.base_url,
            model=settings.triage.model,
            json_schema=pipeline.triage.client.schema_supported,
        ),
        analysis_ai=AIEndpointOut(
            base_url=settings.analysis.base_url,
            model=settings.analysis.model,
            json_schema=pipeline.analysis.client.schema_supported,
        ),
        faces=FacesState(
            enabled=faces is not None,
            available=faces is not None and faces.available,
            reason=faces.unavailable_reason if faces is not None else "Wyłączone (PHOTOAI_FACES_ENABLED)",
            url=getattr(faces, "url", None),
        ),
        # ścieżki do wyświetlenia – w Dockerze tak, jak widać je na komputerze
        output_dirs=sorted(
            {to_host(d) for (d,) in session.execute(select(Archive.output_dir).where(Archive.output_dir.is_not(None)))}
        ),
        output_dir=to_host(str(settings.output_dir)) if settings.output_dir else None,
    )


@router.post("/pause", status_code=204)
def pause(pipeline: Pipeline = Depends(get_pipeline)) -> None:
    """Wstrzymuje wszystkie etapy po bieżącym pliku. Stan przetrwa restart."""
    pipeline.set_paused(True)


@router.post("/resume", status_code=204)
def resume(pipeline: Pipeline = Depends(get_pipeline)) -> None:
    pipeline.set_paused(False)


@router.post("/retry-failed-triage")
def retry_failed_triage(
    session: Session = Depends(get_session),
    pipeline: Pipeline = Depends(get_pipeline),
) -> dict[str, int]:
    """Zeruje licznik prób zdjęć, dla których model zwracał niepoprawny JSON."""
    count = session.execute(
        update(Photo)
        .where(Photo.status == PhotoStatus.NEW, Photo.error.is_(None), Photo.triage_attempts > 0)
        .values(triage_attempts=0, ai_error=None)
    ).rowcount
    session.commit()
    pipeline.notify("triage")
    return {"requeued": count or 0}


@router.post("/organize", response_model=OrganizeOut)
def organize_photos(
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> OrganizeOut:
    """Układa przeanalizowane zdjęcia w <folder pomocniczy>/Posortowane/Rok/Miesiac/Folder i .../Osoby."""
    return OrganizeOut(**vars(organize(session, settings)))


@router.post("/redetect-faces")
def redetect_faces(pipeline: Pipeline = Depends(get_pipeline), settings: Settings = Depends(get_settings)) -> dict[str, int]:
    """Wykrywa twarze jeszcze raz na wszystkich przeanalizowanych zdjęciach (miejsce i sceneria zostają)."""
    if not (settings.analysis_enabled and settings.faces_enabled):
        raise HTTPException(409, "Rozpoznawanie twarzy jest wyłączone – włącz je w Ustawieniach (Twarze i osoby).")
    return {"queued": pipeline.analysis.reset_faces()}


@router.post("/recluster", response_model=ClusterOut)
def recluster(pipeline: Pipeline = Depends(get_pipeline)) -> ClusterOut:
    """Ponownie grupuje wszystkie twarze w osoby (DBSCAN)."""
    return ClusterOut(**vars(pipeline.analysis.recluster()))
