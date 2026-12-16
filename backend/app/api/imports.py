from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Archive
from ..schemas import ImportCandidate, ImportListing
from .deps import get_session, get_settings

router = APIRouter(prefix="/imports", tags=["imports"])

MAX_LISTED = 5000


@router.get("", response_model=ImportListing)
def list_importable_archives(
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> ImportListing:
    """Pliki .zip w katalogach importu (PHOTOAI_IMPORT_DIRS) wraz ze stanem rejestracji."""
    registered = {a.path: a for a in session.scalars(select(Archive))}
    items: list[ImportCandidate] = []
    for root in settings.import_dirs:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if len(items) >= MAX_LISTED:
                break
            if path.suffix.lower() != ".zip" or not path.is_file():
                continue
            resolved = path.resolve()
            stat = resolved.stat()
            archive = registered.get(str(resolved))
            items.append(
                ImportCandidate(
                    path=str(resolved),
                    name=path.relative_to(root).as_posix(),
                    size=stat.st_size,
                    modified_at=datetime.fromtimestamp(stat.st_mtime),
                    archive_id=archive.id if archive else None,
                    archive_status=archive.status if archive else None,
                )
            )
    return ImportListing(import_dirs=[str(d) for d in settings.import_dirs], items=items)


def is_within_import_dirs(path: Path, settings: Settings) -> bool:
    return not settings.import_dirs or any(root == path or root in path.parents for root in settings.import_dirs)
