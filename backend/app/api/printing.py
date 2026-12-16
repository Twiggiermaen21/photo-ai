"""Zakładka „Druk”: odbitki ułożone na kartkach A4, gotowe do wydruku na zwykłej drukarce i pocięcia."""
from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from ..config import Settings
from ..models import Photo
from ..schemas import PrintFormat, PrintRequest
from ..services.printing import FORMAT_LABELS, FORMATS, PAPER_MM, PrintError, layout_for, paginate, write_pdf
from .deps import get_session, get_settings

log = logging.getLogger(__name__)

router = APIRouter(prefix="/print", tags=["print"])

MAX_PRINTS = 500  # odbitek w jednym PDF – większe zamówienia lepiej dzielić


@router.get("/formats", response_model=list[PrintFormat])
def formats() -> list[PrintFormat]:
    out = []
    for key in FORMATS:
        lay = layout_for(key)
        out.append(
            PrintFormat(
                key=key,
                label=FORMAT_LABELS[key],
                paper=PAPER_MM,
                cell_w=lay.cell_w,
                cell_h=lay.cell_h,
                cols=lay.cols,
                rows=lay.rows,
                per_page=lay.per_page,
                origin_x=lay.origin_x,
                origin_y=lay.origin_y,
            )
        )
    return out


@router.post(
    "/pdf",
    response_class=FileResponse,
    responses={200: {"content": {"application/pdf": {}}, "description": "Kartki A4 do wydruku w skali 100%"}},
)
def make_pdf(
    body: PrintRequest,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    total = sum(i.copies for i in body.items)
    if total > MAX_PRINTS:
        raise HTTPException(422, f"Za dużo odbitek naraz ({total}). Jeden PDF mieści najwyżej {MAX_PRINTS} – podziel zamówienie.")

    ids = list(dict.fromkeys(i.id for i in body.items))
    photos = {p.id: p for p in session.scalars(select(Photo).where(Photo.id.in_(ids)))}
    missing = [pid for pid in ids if pid not in photos or not Path(photos[pid].current_path).is_file()]
    if missing:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            {"message": f"Brak pliku na dysku dla {len(missing)} zdjęć – usuń je z listy do druku.", "missing": missing},
        )

    layout = layout_for(body.format)
    sequence = [i.id for i in body.items for _ in range(i.copies)]
    pages = paginate(sequence, layout.per_page)
    sources = {pid: Path(photos[pid].current_path) for pid in ids}

    work = settings.data_dir / "print"
    work.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="druk-", suffix=".pdf", dir=work)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as out:
            write_pdf(out, pages, sources, layout, body.fit, body.cut_marks)
    except PrintError as exc:
        tmp.unlink(missing_ok=True)
        log.info("Druk: nie da się przygotować zdjęcia %s: %s", exc.photo_id, exc)
        raise HTTPException(
            422, {"message": "Jednego ze zdjęć nie da się otworzyć – usuń je z listy do druku.", "missing": [exc.photo_id]}
        ) from exc
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise

    return FileResponse(
        tmp,
        media_type="application/pdf",
        filename=f"odbitki-{body.format}-{len(pages)}-kartek.pdf",
        background=BackgroundTask(tmp.unlink, missing_ok=True),
    )
