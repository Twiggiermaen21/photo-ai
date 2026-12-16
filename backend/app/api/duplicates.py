from __future__ import annotations

from collections import defaultdict

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import DuplicateKind, Photo, PhotoStatus
from ..schemas import DuplicateGroup, DuplicateGroupPage, PhotoOut
from .deps import get_session

router = APIRouter(prefix="/duplicate-groups", tags=["photos"])


@router.get("", response_model=DuplicateGroupPage)
def list_duplicate_groups(
    kind: DuplicateKind | None = None,
    archive_id: int | None = Query(None, description="Tylko grupy, w których jest duplikat z tego archiwum"),
    limit: int = Query(24, ge=1, le=200),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),
) -> DuplicateGroupPage:
    """Oryginał + odłożone duplikaty; największe grupy najpierw."""
    conditions = [Photo.status == PhotoStatus.DUPLICATE, Photo.duplicate_of_id.is_not(None)]
    if kind is not None:
        conditions.append(Photo.duplicate_kind == kind)
    if archive_id is not None:
        conditions.append(Photo.archive_id == archive_id)

    total = session.scalar(select(func.count(func.distinct(Photo.duplicate_of_id))).where(*conditions)) or 0
    original_ids = list(
        session.scalars(
            select(Photo.duplicate_of_id)
            .where(*conditions)
            .group_by(Photo.duplicate_of_id)
            .order_by(func.count().desc(), Photo.duplicate_of_id)
            .limit(limit)
            .offset(offset)
        )
    )
    originals = {p.id: p for p in session.scalars(select(Photo).where(Photo.id.in_(original_ids)))}
    members: dict[int, list[Photo]] = defaultdict(list)
    for dup in session.scalars(
        select(Photo)
        .where(Photo.duplicate_of_id.in_(original_ids), Photo.status == PhotoStatus.DUPLICATE)
        .order_by(Photo.id)
    ):
        members[dup.duplicate_of_id].append(dup)

    return DuplicateGroupPage(
        total=total,
        limit=limit,
        offset=offset,
        items=[
            DuplicateGroup(
                original=PhotoOut.model_validate(originals[oid]),
                duplicates=[PhotoOut.model_validate(d) for d in members[oid]],
            )
            for oid in original_ids
            if oid in originals
        ],
    )
