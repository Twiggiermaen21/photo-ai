"""Zakładka „Filmy”: filmy z archiwów ZIP ułożone wg daty i miejsca, bez AI."""
from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from ..config import Settings
from ..models import Archive, ArchiveStatus, Video
from ..schemas import VideoArchiveError, VideoOut, VideoPage, VideoSummary
from ..services.layout import archive_label
from ..services.videos import videos_root
from ..settings_registry import to_host
from ..worker.pipeline import Pipeline
from .deps import get_pipeline, get_session, get_settings

router = APIRouter(prefix="/videos", tags=["videos"])

VideoFilter = Literal["all", "no_date", "no_place", "duplicates"]


def _archive_name(archive: Archive) -> str:
    return archive.path.replace("\\", "/").rsplit("/", 1)[-1]


def _count(session: Session, *conditions) -> int:
    return session.scalar(select(func.count()).select_from(Video).where(*conditions)) or 0


@router.get("/summary", response_model=VideoSummary)
def summary(session: Session = Depends(get_session), settings: Settings = Depends(get_settings)) -> VideoSummary:
    done = Archive.status == ArchiveStatus.DONE
    archives_done = session.scalar(select(func.count()).select_from(Archive).where(done)) or 0
    scanned = session.scalar(select(func.count()).select_from(Archive).where(done, Archive.videos_scanned_at.is_not(None))) or 0
    extracted = Video.current_path.is_not(None)
    roots = {
        to_host(str(videos_root(a, settings)))
        for a in session.scalars(select(Archive).where(Archive.id.in_(select(Video.archive_id).where(extracted))))
    }
    errors = [
        VideoArchiveError(archive_id=a.id, name=_archive_name(a), error=a.videos_error)
        for a in session.scalars(select(Archive).where(Archive.videos_error.is_not(None)).order_by(Archive.id))
    ]
    return VideoSummary(
        enabled=settings.videos_enabled,
        timezone=settings.timezone,
        archives_done=archives_done,
        archives_scanned=scanned,
        archives_waiting=archives_done - scanned,
        videos=_count(session, extracted),
        duplicates=_count(session, Video.duplicate_of_id.is_not(None)),
        with_date=_count(session, extracted, Video.taken_at.is_not(None)),
        with_place=_count(session, extracted, Video.gps_latitude.is_not(None)),
        without_date=_count(session, extracted, Video.taken_at.is_(None)),
        total_bytes=session.scalar(select(func.coalesce(func.sum(Video.file_size), 0)).where(extracted)) or 0,
        moved=_count(session, extracted, Video.current_path == Video.sorted_path),
        folders=sorted(roots),
        errors=errors,
    )


@router.get("", response_model=VideoPage)
def list_videos(
    filter: VideoFilter = "all",
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> VideoPage:
    conditions = {
        "all": (Video.current_path.is_not(None),),
        "no_date": (Video.current_path.is_not(None), Video.taken_at.is_(None)),
        "no_place": (Video.current_path.is_not(None), Video.gps_latitude.is_(None)),
        "duplicates": (Video.duplicate_of_id.is_not(None),),
    }[filter]
    total = _count(session, *conditions)
    original = aliased(Video)
    rows = session.execute(
        select(Video, Archive, original.path_in_archive)
        .join(Archive, Archive.id == Video.archive_id)
        .outerjoin(original, original.id == Video.duplicate_of_id)
        .where(*conditions)
        .order_by(Video.taken_at.is_(None), Video.taken_at, Video.id)
        .limit(limit)
        .offset(offset)
    ).all()
    items = []
    for v, archive, original_name in rows:
        folder = None
        if v.sorted_path:
            try:
                folder = Path(v.sorted_path).parent.relative_to(videos_root(archive, settings)).as_posix()
            except ValueError:
                folder = None
        items.append(
            VideoOut(
                id=v.id,
                archive_id=archive.id,
                archive_name=archive_label(archive),
                name=PurePosixPath(v.path_in_archive.replace("\\", "/")).name,
                path_in_archive=v.path_in_archive,
                folder=folder,
                sorted_path=to_host(v.sorted_path) if v.sorted_path else None,
                file_size=v.file_size,
                taken_at=v.taken_at,
                date_source=v.date_source,
                location_name=v.location_name,
                gps_latitude=v.gps_latitude,
                gps_longitude=v.gps_longitude,
                duration_s=v.duration_s,
                width=v.width,
                height=v.height,
                duplicate_of_id=v.duplicate_of_id,
                duplicate_of_name=PurePosixPath(original_name.replace("\\", "/")).name if original_name else None,
                error=v.error,
            )
        )
    return VideoPage(total=total, limit=limit, offset=offset, items=items)


@router.post("/rescan")
def rescan(pipeline: Pipeline = Depends(get_pipeline)) -> dict[str, int]:
    """Przeszukaj wszystkie rozpakowane archiwa jeszcze raz (wypakowane filmy zostają, dochodzą brakujące)."""
    return {"queued": pipeline.videos.rescan()}
