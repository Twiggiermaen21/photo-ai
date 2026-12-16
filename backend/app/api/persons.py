from __future__ import annotations

from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Face, Person, Photo, PhotoStatus
from ..schemas import PersonOut, PersonUpdate
from .deps import get_session

router = APIRouter(prefix="/persons", tags=["persons"])

SAMPLES = 6


@router.get("", response_model=list[PersonOut])
def list_persons(session: Session = Depends(get_session)) -> list[PersonOut]:
    """Osoby (klastry twarzy), od najczęściej występujących."""
    persons = {p.id: p for p in session.scalars(select(Person))}
    face_counts = dict(
        session.execute(
            select(Face.person_id, func.count()).where(Face.person_id.is_not(None)).group_by(Face.person_id)
        ).all()
    )
    photos: dict[int, list[int]] = defaultdict(list)
    for person_id, photo_id in session.execute(
        select(Face.person_id, Face.photo_id)
        .join(Photo, Photo.id == Face.photo_id)
        .where(Face.person_id.is_not(None), Photo.status != PhotoStatus.DELETED)
        .distinct()
        .order_by(Face.person_id, Face.photo_id)
    ):
        photos[person_id].append(photo_id)
    result = [
        PersonOut(
            id=pid,
            name=p.name,
            folder_name=p.name or p.folder_name,
            faces=face_counts.get(pid, 0),
            photos=len(photos[pid]),
            sample_photo_ids=photos[pid][:SAMPLES],
        )
        for pid, p in persons.items()
        if photos[pid]  # osoba, której wszystkie zdjęcia usunięto, znika z listy
    ]
    return sorted(result, key=lambda r: (-r.photos, r.id))


@router.patch("/{person_id}", response_model=PersonOut)
def rename_person(person_id: int, body: PersonUpdate, session: Session = Depends(get_session)) -> PersonOut:
    """Nazwa osoby – używana jako nazwa folderu w Posortowane/Osoby."""
    person = session.get(Person, person_id)
    if person is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Osoba nie istnieje")
    person.name = (body.name or "").strip() or None
    session.commit()
    return next(p for p in list_persons(session) if p.id == person_id)
