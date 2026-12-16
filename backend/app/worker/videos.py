"""Etap „Filmy”: przeszukuje rozpakowane archiwa pod kątem filmów (bez AI).

Archiwum trafia do kolejki, gdy jego zdjęcia są już rozpakowane (status DONE), a filmy jeszcze
nie przeszukane (videos_scanned_at IS NULL). Zdjęcia mają pierwszeństwo: dopóki etap rozpakowania
ma pracę, filmy czekają.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from sqlalchemy import select

from ..models import Archive, ArchiveStatus, utcnow
from ..services.extractor import ArchiveError
from ..services.videos import OutOfSpace, scan_archive
from .base import BackgroundStage, StageStopped

log = logging.getLogger(__name__)


def videos_queue_filter():
    return (Archive.status == ArchiveStatus.DONE, Archive.videos_scanned_at.is_(None))


class VideoWorker(BackgroundStage):
    name = "videos"
    cancellable = False  # kopiuje pliki w wątku – zatrzymuje się w checkpoint()

    def __init__(self, settings, session_factory, pipeline):
        super().__init__(settings, session_factory, pipeline)
        self.enabled = settings.videos_enabled
        self.current_archive_id: Optional[int] = None

    async def step(self) -> bool:
        if self.pipeline.ingest.busy or await asyncio.to_thread(self._ingest_waiting):
            return False  # najpierw zdjęcia
        archive_id = await asyncio.to_thread(self._next)
        if archive_id is None:
            return False
        self.current_archive_id = archive_id
        try:
            await asyncio.to_thread(self._scan, archive_id)
        finally:
            self.current_archive_id = None
        return True

    def _ingest_waiting(self) -> bool:
        with self.session_factory() as s:
            return (
                s.scalar(
                    select(Archive.id)
                    .where(Archive.status.in_((ArchiveStatus.PENDING, ArchiveStatus.PROCESSING)))
                    .limit(1)
                )
                is not None
            )

    def _next(self) -> Optional[int]:
        with self.session_factory() as s:
            return s.scalar(select(Archive.id).where(*videos_queue_filter()).order_by(Archive.id).limit(1))

    def _scan(self, archive_id: int) -> None:
        with self.session_factory() as s:
            archive = s.get(Archive, archive_id)
            if archive is None:
                return
            error = None
            try:
                scan_archive(s, archive, self.settings, self.checkpoint, self._on_file)
            except StageStopped:
                s.rollback()
                raise
            except (OutOfSpace, ArchiveError) as exc:
                s.rollback()
                error = str(exc)
            except Exception as exc:  # noqa: BLE001 – błąd jednego archiwum nie zatrzymuje kolejki
                s.rollback()
                log.exception("Filmy: błąd archiwum %s", archive_id)
                error = f"{type(exc).__name__}: {exc}"
            archive = s.get(Archive, archive_id)
            archive.videos_error = error[:2000] if error else None
            archive.videos_scanned_at = utcnow()
            s.commit()
            if error:
                self.last_error = error[:500]

    def _on_file(self, name: str) -> None:
        self.current = name

    def rescan(self) -> int:
        """Wszystkie rozpakowane archiwa do przeszukania od nowa (filmy już wypakowane zostają)."""
        with self.session_factory() as s:
            archives = s.scalars(select(Archive).where(Archive.status == ArchiveStatus.DONE)).all()
            for a in archives:
                a.videos_scanned_at = None
                a.videos_error = None
            s.commit()
        self.last_error = None
        self.notify()
        return len(archives)
