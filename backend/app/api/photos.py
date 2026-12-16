from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Photo, PhotoStatus
from ..schemas import PhotoDetail, PhotoOut, PhotoPage
from .deps import get_session

router = APIRouter(prefix="/photos", tags=["photos"])


@router.get("", response_model=PhotoPage)
def list_photos(
    status_filter: PhotoStatus | None = Query(None, alias="status"),
    archive_id: int | None = None,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
) -> PhotoPage:
    conditions = []
    if status_filter is not None:
        conditions.append(Photo.status == status_filter)
    if archive_id is not None:
        conditions.append(Photo.archive_id == archive_id)
    total = session.scalar(select(func.count()).select_from(Photo).where(*conditions)) or 0
    items = session.scalars(select(Photo).where(*conditions).order_by(Photo.id).limit(limit).offset(offset)).all()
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
    )
