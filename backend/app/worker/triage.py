"""Etap 2: NEW -> PHOTO | TRASH_CANDIDATE (szybki VLM w LAN)."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings
from ..models import Category, Photo, PhotoStatus, utcnow
from ..services.layout import relocate
from ..services.triage import TRIAGE_PROMPT, TRIAGE_SYSTEM, TriageAnswer
from ..services.vlm import AIBadResponse, AIUnavailable, VisionClient, encode_image
from .base import BackgroundStage

if TYPE_CHECKING:
    from .pipeline import Pipeline

log = logging.getLogger(__name__)


def triage_queue_filter():
    """Zdjęcia czekające na triage: nowe, czytelne, bez wyczerpanych prób."""
    return (Photo.status == PhotoStatus.NEW, Photo.error.is_(None))


class TriageWorker(BackgroundStage):
    name = "triage"

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        pipeline: "Pipeline",
        client: Optional[VisionClient] = None,
    ):
        super().__init__(settings, session_factory, pipeline)
        self.enabled = settings.triage_enabled
        self._owns_client = client is None  # cudzego klienta (testy) nie zamykamy – przeżyje restart etapu
        self.client = client or VisionClient(settings.triage, settings.ai_retries, settings.ai_retry_base_delay_s)

    async def on_stop(self) -> None:
        if self._owns_client:
            await self.client.close()

    # --- baza (wątki) ----------------------------------------------------------
    def _next_batch(self) -> list[tuple[int, str, str]]:
        limit = max(1, self.settings.triage.concurrency) * 2
        with self.session_factory() as s:
            rows = s.execute(
                select(Photo.id, Photo.current_path, Photo.path_in_archive)
                .where(*triage_queue_filter(), Photo.triage_attempts < self.settings.triage_max_attempts)
                .order_by(Photo.id)
                .limit(limit)
            ).all()
        return [(r.id, r.current_path, r.path_in_archive) for r in rows]

    def _save(self, photo_id: int, answer: TriageAnswer) -> bool:
        category = answer.as_category
        status = PhotoStatus.PHOTO if category == Category.PHOTO else PhotoStatus.TRASH_CANDIDATE
        with self.session_factory() as s:
            # Warunek na status: w międzyczasie Etap 1 mógł uznać zdjęcie za duplikat.
            updated = s.execute(
                update(Photo)
                .where(Photo.id == photo_id, Photo.status == PhotoStatus.NEW)
                .values(
                    status=status,
                    category=category,
                    category_confidence=answer.confidence,
                    category_reason=answer.reason.strip()[:200],
                    triaged_at=utcnow(),
                    ai_error=None,
                    updated_at=utcnow(),
                )
            ).rowcount
            if updated:
                photo = s.get(Photo, photo_id)
                relocate(photo, photo.archive, self.settings)  # -> Zdjecia/ albo Kosz/<kategoria>/
            s.commit()
        return bool(updated)

    def _record_failure(self, photo_id: int, message: str) -> None:
        with self.session_factory() as s:
            s.execute(
                update(Photo)
                .where(Photo.id == photo_id, Photo.status == PhotoStatus.NEW)
                .values(triage_attempts=Photo.triage_attempts + 1, ai_error=message[:500], updated_at=utcnow())
            )
            s.commit()

    # --- przetwarzanie ---------------------------------------------------------
    async def step(self) -> bool:
        batch = await asyncio.to_thread(self._next_batch)
        if not batch:
            return False
        results = await asyncio.gather(*(self._one(*item) for item in batch), return_exceptions=True)
        for r in results:  # AIUnavailable -> przerwa całego etapu (obsługuje BackgroundStage)
            if isinstance(r, AIUnavailable):
                raise r
            if isinstance(r, BaseException):
                raise r
        self.pipeline.notify("analysis")
        return True

    async def _one(self, photo_id: int, path: str, name: str) -> None:
        self.current = Path(name).name
        try:
            image = await asyncio.to_thread(encode_image, Path(path), self.settings.triage.max_side)
        except FileNotFoundError:
            return  # plik przeniesiony (np. właśnie stał się duplikatem) – wróci w kolejnej porcji, jeśli trzeba
        except Exception as exc:
            await asyncio.to_thread(self._record_failure, photo_id, f"Nie można przygotować obrazu: {exc}")
            return
        try:
            answer = await self.client.ask_json(
                system=TRIAGE_SYSTEM,
                prompt=TRIAGE_PROMPT,
                image_data_url=image,
                schema_name="triage",
                model=TriageAnswer,
                max_tokens=200,
            )
        except AIBadResponse as exc:
            log.info("Triage %s: niepoprawna odpowiedź modelu: %s", photo_id, exc)
            await asyncio.to_thread(self._record_failure, photo_id, str(exc))
            return
        await asyncio.to_thread(self._save, photo_id, answer)
