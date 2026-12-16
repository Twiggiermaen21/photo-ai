"""Asynchroniczny worker: ZIP -> wypakowanie -> SHA-256/pHash/EXIF -> deduplikacja.

Kolejką jest tabela `archives` (status PENDING), więc zlecenia przetrwają restart.
Archiwa są przetwarzane po kolei (decyzje o duplikatach muszą być sekwencyjne),
a analiza plików w obrębie archiwum idzie równolegle w puli wątków.
"""
from __future__ import annotations

import asyncio
import logging
import shutil
import threading
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings
from ..models import Archive, ArchiveStatus, Photo, PhotoStatus, utcnow
from ..services.dedup import Deduplicator, DuplicateIndex
from ..services.extractor import ArchiveError, extract_images
from ..services.imaging import analyze_file

log = logging.getLogger(__name__)


class _Interrupted(Exception):
    pass


class IngestWorker:
    def __init__(self, settings: Settings, session_factory: sessionmaker[Session]):
        self.settings = settings
        self.session_factory = session_factory
        self.current_archive_id: Optional[int] = None
        self._wake: Optional[asyncio.Event] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._task: Optional[asyncio.Task] = None
        self._stop = threading.Event()
        self._dedup: Optional[Deduplicator] = None

    # --- cykl życia ----------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        self._stop.clear()
        await asyncio.to_thread(self._recover)
        self._task = asyncio.create_task(self._run(), name="ingest-worker")

    async def stop(self) -> None:
        self._stop.set()
        self.notify()
        if self._task:
            await self._task

    def notify(self) -> None:
        """Budzi workera; bezpieczne do wywołania z dowolnego wątku."""
        if self._loop and self._wake and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._wake.set)

    async def _run(self) -> None:
        assert self._wake is not None
        while not self._stop.is_set():
            self._wake.clear()  # przed sprawdzeniem kolejki – żeby nie zgubić notify()
            archive_id = await asyncio.to_thread(self._claim_next)
            if archive_id is None:
                await self._wake.wait()
                continue
            self.current_archive_id = archive_id
            try:
                await asyncio.to_thread(self._process_archive, archive_id)
            except Exception:  # nie pozwól, by jeden błąd zabił workera
                log.exception("Nieoczekiwany błąd przy archiwum %s", archive_id)
            finally:
                self.current_archive_id = None

    # --- operacje na bazie (wątek roboczy) -----------------------------------
    def _recover(self) -> None:
        """Archiwa przerwane w trakcie (crash/stop) wracają do kolejki."""
        with self.session_factory() as s:
            s.execute(
                update(Archive).where(Archive.status == ArchiveStatus.PROCESSING).values(status=ArchiveStatus.PENDING)
            )
            s.commit()
            self._rebuild_index(s)

    def _rebuild_index(self, s: Session, exclude: Iterable[int] = ()) -> None:
        index = DuplicateIndex.from_db(s, self.settings.phash_threshold, exclude)
        self._dedup = Deduplicator(index, self.settings.extracted_dir, self.settings.duplicates_dir)

    def _claim_next(self) -> Optional[int]:
        with self.session_factory() as s:
            archive = s.scalars(
                select(Archive).where(Archive.status == ArchiveStatus.PENDING).order_by(Archive.id).limit(1)
            ).first()
            if archive is None:
                return None
            archive.status = ArchiveStatus.PROCESSING
            archive.started_at = utcnow()
            archive.finished_at = None
            archive.error = None
            s.commit()
            return archive.id

    def _reset_archive(self, s: Session, archive: Archive) -> None:
        """Usuwa ślady poprzedniej (przerwanej/nieudanej) próby przetworzenia archiwum."""
        photo_ids = select(Photo.id).where(Photo.archive_id == archive.id)
        if s.scalar(select(Photo.id).where(Photo.archive_id == archive.id).limit(1)) is not None:
            assert self._dedup is not None
            # Zdjęcia z innych archiwów wskazujące na zdjęcia z tego archiwum: przywracamy
            # je, a po usunięciu archiwum klasyfikujemy od nowa (w kolejności dodania).
            orphans = list(
                s.scalars(
                    select(Photo)
                    .where(Photo.duplicate_of_id.in_(photo_ids), Photo.archive_id != archive.id)
                    .order_by(Photo.id)
                )
            )
            for dep in orphans:
                self._dedup.restore(dep)
            s.execute(update(Photo).where(Photo.archive_id == archive.id).values(duplicate_of_id=None))
            s.execute(delete(Photo).where(Photo.archive_id == archive.id))
            s.commit()
            self._rebuild_index(s, exclude=[dep.id for dep in orphans])
            for dep in orphans:
                self._dedup.classify(s, dep)
            s.commit()
        for root in (self.settings.extracted_dir, self.settings.duplicates_dir):
            shutil.rmtree(root / str(archive.id), ignore_errors=True)
        archive.files_total = archive.files_processed = archive.files_skipped = 0
        archive.skipped_extensions = {}
        s.commit()

    def _process_archive(self, archive_id: int) -> None:
        with self.session_factory() as s:
            archive = s.get(Archive, archive_id)
            assert archive is not None
            log.info("Przetwarzanie archiwum %s: %s", archive.id, archive.path)
            try:
                self._reset_archive(s, archive)
                result = extract_images(
                    Path(archive.path),
                    self.settings.extracted_dir / str(archive.id),
                    self.settings.max_archive_uncompressed_bytes,
                )
                archive.files_total = len(result.files)
                archive.files_skipped = result.skipped
                archive.skipped_extensions = result.skipped_extensions
                s.commit()
                if result.skipped:
                    log.info(
                        "Archiwum %s: pominięto %s plików nie-graficznych: %s",
                        archive.id,
                        result.skipped,
                        ", ".join(f"{ext}×{n}" for ext, n in result.skipped_extensions.items()),
                    )
                self._ingest_files(s, archive, result.files)
            except _Interrupted:
                s.rollback()
                log.info("Archiwum %s przerwane – wróci do kolejki przy następnym starcie", archive_id)
                return
            except Exception as exc:
                s.rollback()
                if not isinstance(exc, ArchiveError):
                    log.exception("Błąd archiwum %s", archive_id)
                archive = s.get(Archive, archive_id)
                archive.status = ArchiveStatus.FAILED
                archive.error = f"{type(exc).__name__}: {exc}"[:2000]
                archive.finished_at = utcnow()
                s.commit()
                self._rebuild_index(s)  # indeks mógł zawierać wpisy z wycofanej transakcji
                return

            archive.status = ArchiveStatus.DONE
            archive.finished_at = utcnow()
            s.commit()
            log.info("Archiwum %s gotowe: %s zdjęć", archive_id, archive.files_processed)

    def _ingest_files(self, s: Session, archive: Archive, files) -> None:
        assert self._dedup is not None
        pool = ThreadPoolExecutor(max_workers=self.settings.analysis_threads, thread_name_prefix="analyze")
        try:
            # pool.map zachowuje kolejność -> deterministyczne decyzje o duplikatach
            for ef, info in zip(files, pool.map(lambda f: analyze_file(f.path), files)):
                if self._stop.is_set():
                    raise _Interrupted()
                photo = Photo(
                    archive_id=archive.id,
                    path_in_archive=ef.path_in_archive,
                    extracted_path=str(ef.path),
                    current_path=str(ef.path),
                    status=PhotoStatus.NEW,
                    file_modified_at=ef.zip_modified_at,
                    **vars(info),
                )
                s.add(photo)
                s.flush()
                self._dedup.classify(s, photo)
                archive.files_processed += 1
                # commit per plik: stan pliku na dysku i w bazie zawsze zgodny
                s.commit()
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
