from __future__ import annotations

import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Archive, ArchiveStatus, Photo, PhotoStatus
from ..schemas import ArchiveCreate, ArchiveDetail, ArchiveOut, EnqueueResult, RejectedPath
from ..worker.pipeline import Pipeline
from .deps import get_pipeline, get_session, get_settings
from ..services.scene import safe_folder_name

router = APIRouter(prefix="/archives", tags=["archives"])


def _validate_zip(raw: str, settings: Settings) -> tuple[Path | None, str | None]:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        return None, "Ścieżka musi być absolutna"
    # Przed sprawdzeniem istnienia – nie zdradzamy, czy plik spoza dozwolonych katalogów istnieje.
    if not settings.is_allowed(path.resolve()):
        return None, "Ścieżka jest poza dozwolonymi katalogami (PHOTOAI_BROWSE_ROOTS)"
    try:
        path = path.resolve(strict=True)
    except (OSError, RuntimeError):
        return None, "Plik nie istnieje"
    if not path.is_file():
        return None, "To nie jest plik"
    if not zipfile.is_zipfile(path):
        return None, "To nie jest poprawne archiwum ZIP"
    return path, None


def _prepare_output_dir(raw: Path, settings: Settings) -> str | None:
    """Tworzy folder pomocniczy i sprawdza prawo zapisu; zwraca powód odrzucenia albo None."""
    # Folder z .env (PHOTOAI_OUTPUT_DIR) ustawił administrator – może leżeć poza katalogami przeglądania.
    if raw != settings.output_dir and not settings.is_allowed(raw):
        return f"Folder wyników {raw} jest poza dozwolonymi katalogami"
    try:
        raw.mkdir(parents=True, exist_ok=True)
        probe = raw / ".photoai-write-test"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as exc:
        return f"Brak prawa zapisu w {raw}: {exc.strerror or exc}"
    return None


def _unique_label(session: Session, output_dir: str, zip_path: Path, taken: set[tuple[str, str]]) -> str:
    """Nazwa podfolderu archiwum w folderze pomocniczym (np. Zdjecia/wakacje_2019/), unikalna."""
    base = safe_folder_name(zip_path.stem, max_len=60)
    used = {label for (label,) in session.execute(select(Archive.label).where(Archive.output_dir == output_dir))}
    used |= {label for (out, label) in taken if out == output_dir}
    label, n = base, 2
    while label in used:
        label, n = f"{base}_{n}", n + 1
    return label


@router.post("", response_model=EnqueueResult, status_code=status.HTTP_202_ACCEPTED)
def enqueue_archives(
    body: ArchiveCreate,
    session: Session = Depends(get_session),
    pipeline: Pipeline = Depends(get_pipeline),
    settings: Settings = Depends(get_settings),
) -> EnqueueResult:
    """Dodaje archiwa ZIP do kolejki. Przetwarzane są po kolei, w kolejności dodania.

    Wyniki każdego archiwum trafiają do folderu pomocniczego (`output_dir`; domyślnie
    PHOTOAI_OUTPUT_DIR z .env, a gdy nie jest ustawiony – <katalog ZIP-a>/PhotoAI):
    Oczekujace, Zdjecia, Kosz, Powtorzenia, Nieczytelne, Posortowane.
    """
    queued: list[Archive] = []
    rejected: list[RejectedPath] = []
    seen: set[str] = set()
    labels: set[tuple[str, str]] = set()
    checked_outputs: dict[str, str | None] = {}
    for raw in body.paths:
        path, reason = _validate_zip(raw, settings)
        if path is None:
            rejected.append(RejectedPath(path=raw, reason=reason or "Błąd"))
            continue
        key = str(path)
        existing = session.scalar(select(Archive).where(Archive.path == key))
        if key in seen or existing is not None:
            state = f" (status {existing.status.value}, id {existing.id})" if existing else ""
            rejected.append(RejectedPath(path=raw, reason=f"Archiwum jest już zarejestrowane{state}"))
            continue
        output = (
            Path(body.output_dir).expanduser().resolve()
            if body.output_dir
            else settings.default_output_for(path.parent)
        )
        out_key = str(output)
        if out_key not in checked_outputs:
            checked_outputs[out_key] = _prepare_output_dir(output, settings)
        if checked_outputs[out_key]:
            rejected.append(RejectedPath(path=raw, reason=checked_outputs[out_key]))
            continue
        seen.add(key)
        label = _unique_label(session, out_key, path, labels)
        labels.add((out_key, label))
        archive = Archive(path=key, output_dir=out_key, label=label, status=ArchiveStatus.PENDING)
        session.add(archive)
        queued.append(archive)
    session.commit()
    if queued:
        pipeline.notify("ingest")
    return EnqueueResult(queued=[ArchiveOut.model_validate(a) for a in queued], rejected=rejected)


@router.get("", response_model=list[ArchiveOut])
def list_archives(
    status_filter: ArchiveStatus | None = Query(None, alias="status"),
    session: Session = Depends(get_session),
):
    query = select(Archive).order_by(Archive.id)
    if status_filter is not None:
        query = query.where(Archive.status == status_filter)
    return session.scalars(query).all()


def _get_or_404(session: Session, archive_id: int) -> Archive:
    archive = session.get(Archive, archive_id)
    if archive is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Archiwum nie istnieje")
    return archive


@router.get("/{archive_id}", response_model=ArchiveDetail)
def get_archive(archive_id: int, session: Session = Depends(get_session)) -> ArchiveDetail:
    archive = _get_or_404(session, archive_id)
    counts = dict(
        session.execute(
            select(Photo.status, func.count()).where(Photo.archive_id == archive_id).group_by(Photo.status)
        ).all()
    )
    return ArchiveDetail(
        **ArchiveOut.model_validate(archive).model_dump(),
        photos_by_status={s: counts.get(s, 0) for s in PhotoStatus},
    )


@router.post("/{archive_id}/retry", response_model=ArchiveOut, status_code=status.HTTP_202_ACCEPTED)
def retry_archive(
    archive_id: int,
    session: Session = Depends(get_session),
    pipeline: Pipeline = Depends(get_pipeline),
):
    """Ponownie kolejkuje archiwum, którego przetwarzanie się nie powiodło."""
    archive = _get_or_404(session, archive_id)
    if archive.status != ArchiveStatus.FAILED:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Można ponowić tylko FAILED (jest {archive.status.value})")
    archive.status = ArchiveStatus.PENDING
    archive.error = None
    session.commit()
    pipeline.notify("ingest")
    return archive


@router.delete("/{archive_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_from_queue(archive_id: int, session: Session = Depends(get_session)) -> None:
    """Usuwa z kolejki archiwum, którego przetwarzanie jeszcze się nie zaczęło."""
    archive = _get_or_404(session, archive_id)
    if archive.status != ArchiveStatus.PENDING:
        raise HTTPException(status.HTTP_409_CONFLICT, "Z kolejki można usunąć tylko archiwum, które jeszcze czeka")
    session.delete(archive)
    session.commit()
