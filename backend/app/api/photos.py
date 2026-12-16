from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Face, Photo, PhotoStatus
from ..schemas import FaceOut, PhotoDetail, PhotoOut, PhotoPage
from ..services.thumbnails import THUMBNAIL_SIZES, ensure_thumbnail, thumbnail_path
from .deps import get_session, get_settings

log = logging.getLogger(__name__)

router = APIRouter(prefix="/photos", tags=["photos"])


@router.get("", response_model=PhotoPage)
def list_photos(
    status_filter: list[PhotoStatus] | None = Query(None, alias="status", description="Można podać kilka razy"),
    archive_id: int | None = None,
    person_id: int | None = Query(None, description="Tylko zdjęcia z tą osobą"),
    year: int | None = Query(None, ge=1800, le=2200, description="Tylko zdjęcia z tego roku (data EXIF)"),
    undated: bool = Query(False, description="Tylko zdjęcia bez daty"),
    sort: Literal["added", "taken", "taken_desc"] = Query("added", description="added = kolejność importu, taken = data EXIF, taken_desc = najnowsze najpierw"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
) -> PhotoPage:
    conditions = []
    if status_filter:
        conditions.append(Photo.status.in_(status_filter))
    if archive_id is not None:
        conditions.append(Photo.archive_id == archive_id)
    if person_id is not None:
        conditions.append(Photo.id.in_(select(Face.photo_id).where(Face.person_id == person_id)))
    if year is not None:
        conditions.append(Photo.taken_at >= datetime(year, 1, 1))
        conditions.append(Photo.taken_at < datetime(year + 1, 1, 1))
    if undated:
        conditions.append(Photo.taken_at.is_(None))
    total = session.scalar(select(func.count()).select_from(Photo).where(*conditions)) or 0
    if sort == "added":
        order = (Photo.id,)
    elif sort == "taken":
        order = (Photo.taken_at.is_(None), Photo.taken_at, Photo.id)
    else:
        order = (Photo.taken_at.is_(None), Photo.taken_at.desc(), Photo.id.desc())
    items = session.scalars(select(Photo).where(*conditions).order_by(*order).limit(limit).offset(offset)).all()
    return PhotoPage(total=total, limit=limit, offset=offset, items=[PhotoOut.model_validate(p) for p in items])


@router.get("/{photo_id}", response_model=PhotoDetail)
def get_photo(photo_id: int, session: Session = Depends(get_session)) -> PhotoDetail:
    photo = session.get(Photo, photo_id)
    if photo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Zdjęcie nie istnieje")
    duplicates = session.scalars(select(Photo).where(Photo.duplicate_of_id == photo_id).order_by(Photo.id)).all()
    return PhotoDetail(
        **PhotoOut.model_validate(photo).model_dump(),
        duplicates=[PhotoOut.model_validate(d) for d in duplicates],
        faces=[FaceOut.model_validate(f) for f in photo.faces],
    )


@router.get(
    "/{photo_id}/thumbnail",
    response_class=FileResponse,
    responses={200: {"content": {"image/jpeg": {}}, "description": "Podgląd JPEG"}},
)
def get_thumbnail(
    photo_id: int,
    size: int = Query(THUMBNAIL_SIZES[0], description=f"Jeden z {THUMBNAIL_SIZES}"),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    if size not in THUMBNAIL_SIZES:
        raise HTTPException(422, f"Dozwolone rozmiary: {THUMBNAIL_SIZES}")
    photo = session.get(Photo, photo_id)
    if photo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Zdjęcie nie istnieje")
    source = Path(photo.current_path)
    if not source.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Pliku zdjęcia nie ma już na dysku")
    try:
        path = ensure_thumbnail(source, thumbnail_path(settings.thumbnails_dir, photo.sha256, size), size)
    except Exception as exc:
        log.info("Brak podglądu dla zdjęcia %s: %s", photo_id, exc)
        raise HTTPException(422, "Tego pliku nie da się wyświetlić") from exc
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})
