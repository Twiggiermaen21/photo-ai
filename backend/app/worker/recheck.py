"""Zakładka 4 – drugi przegląd: dobre zdjęcia (PHOTO | ANALYZED) jeszcze raz przez model nastawiony na śmieci.

Pracuje tylko na zdjęciach dodanych do kolejki przyciskiem (recheck_state = PENDING). Znaleziony śmieć
trafia do poczekalni (TRASH_CANDIDATE, plik do Kosz/<kategoria>/) – usunąć go może tylko użytkownik.
Zdjęć oznaczonych przez użytkownika jako „Zachowaj” nie sprawdza.
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings
from ..models import Category, Photo, PhotoStatus, utcnow
from ..services.layout import relocate, sorted_root
from ..services.recheck import RECHECK_PROMPT, RECHECK_SYSTEM
from ..services.triage import TriageAnswer
from ..services.vlm import AIBadResponse, VisionClient, encode_image
from .base import BackgroundStage

if TYPE_CHECKING:
    from .pipeline import Pipeline

log = logging.getLogger(__name__)

PENDING, DONE = "PENDING", "DONE"
RECHECK_STATUSES = (PhotoStatus.PHOTO, PhotoStatus.ANALYZED)


def recheck_eligible():
    """Zdjęcia, które drugi przegląd może sprawdzić: dobre i nieuratowane ręcznie przez użytkownika."""
    return (Photo.status.in_(RECHECK_STATUSES), Photo.kept_by_user.is_(False))


def recheck_queue_filter():
    return (Photo.recheck_state == PENDING, *recheck_eligible())


class RecheckWorker(BackgroundStage):
    name = "recheck"

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        pipeline: "Pipeline",
        client: Optional[VisionClient] = None,
    ):
        super().__init__(settings, session_factory, pipeline)
        self._owns_client = client is None
        # Dokładniejszy model (ten od scenerii) – lepiej czyta tekst na zdjęciach.
        self.client = client or VisionClient(settings.analysis, settings.ai_retries, settings.ai_retry_base_delay_s)

    async def on_stop(self) -> None:
        if self._owns_client:
            await self.client.close()

    # --- baza (wątki) ----------------------------------------------------------
    def _next_batch(self) -> list[tuple[int, str, str]]:
        limit = max(1, self.settings.analysis.concurrency) * 2
        with self.session_factory() as s:
            # Zdjęcia, które w międzyczasie przestały się kwalifikować (np. trafiły do kosza), wypadają z kolejki.
            s.execute(
                update(Photo)
                .where(Photo.recheck_state == PENDING, ~(Photo.status.in_(RECHECK_STATUSES) & Photo.kept_by_user.is_(False)))
                .values(recheck_state=None)
            )
            s.commit()
            rows = s.execute(
                select(Photo.id, Photo.current_path, Photo.path_in_archive)
                .where(*recheck_queue_filter())
                .order_by(Photo.id)
                .limit(limit)
            ).all()
        return [(r.id, r.current_path, r.path_in_archive) for r in rows]

    def _mark_done(self, photo_id: int, error: Optional[str] = None) -> None:
        with self.session_factory() as s:
            values = {"recheck_state": DONE, "rechecked_at": utcnow()}
            if error:
                values["ai_error"] = error[:500]
            s.execute(update(Photo).where(Photo.id == photo_id, Photo.recheck_state == PENDING).values(**values))
            s.commit()

    def _flag(self, photo_id: int, answer: TriageAnswer) -> bool:
        """Śmieć: do poczekalni i do Kosz/<kategoria>/, usunięty z Posortowane/."""
        with self.session_factory() as s:
            updated = s.execute(
                update(Photo)
                .where(Photo.id == photo_id, *recheck_queue_filter())
                .values(
                    status=PhotoStatus.TRASH_CANDIDATE,
                    category=answer.as_category,
                    category_confidence=answer.confidence,
                    category_reason=f"Drugi przegląd: {answer.reason.strip()}"[:200],
                    recheck_state=DONE,
                    rechecked_at=utcnow(),
                    recheck_flagged=True,
                    updated_at=utcnow(),
                )
            ).rowcount
            if updated:
                photo = s.get(Photo, photo_id)
                if photo.sorted_path:
                    sorted_file = Path(photo.sorted_path)
                    # tylko dowiązanie/kopia w Posortowane/ – oryginał przenosi relocate().
                    # Po sprzątaniu Zdjecia/ plik w Posortowane/ jest jedyny – wtedy przenosi go relocate().
                    if sorted_file != Path(photo.current_path) and sorted_root(photo.archive, self.settings) in sorted_file.parents:
                        sorted_file.unlink(missing_ok=True)
                    photo.sorted_path = None
                relocate(photo, photo.archive, self.settings)
            s.commit()
        return bool(updated)

    # --- przetwarzanie ---------------------------------------------------------
    async def step(self) -> bool:
        batch = await asyncio.to_thread(self._next_batch)
        if not batch:
            return False
        results = await asyncio.gather(*(self._one(*item) for item in batch), return_exceptions=True)
        for r in results:  # AIUnavailable -> przerwa etapu, zdjęcia zostają w kolejce
            if isinstance(r, BaseException):
                raise r
        return True

    async def _one(self, photo_id: int, path: str, name: str) -> None:
        self.current = Path(name).name
        try:
            image = await asyncio.to_thread(encode_image, Path(path), self.settings.analysis.max_side)
        except FileNotFoundError:
            await asyncio.to_thread(self._mark_done, photo_id, "Drugi przegląd: brak pliku na dysku")
            return
        except Exception as exc:
            await asyncio.to_thread(self._mark_done, photo_id, f"Drugi przegląd: nie można otworzyć obrazu: {exc}")
            return
        try:
            answer = await self.client.ask_json(
                system=RECHECK_SYSTEM,
                prompt=RECHECK_PROMPT,
                image_data_url=image,
                schema_name="recheck",
                model=TriageAnswer,
                max_tokens=200,
            )
        except AIBadResponse as exc:
            await asyncio.to_thread(self._mark_done, photo_id, f"Drugi przegląd: {exc}")
            return
        junk = answer.as_category != Category.PHOTO and answer.confidence >= self.settings.recheck_min_confidence
        if junk and await asyncio.to_thread(self._flag, photo_id, answer):
            log.info("Drugi przegląd: %s -> %s (%.2f) %s", name, answer.category, answer.confidence, answer.reason)
            return
        await asyncio.to_thread(self._mark_done, photo_id)

    # --- sterowanie z API ------------------------------------------------------
    def enqueue(self, only_unchecked: bool) -> int:
        with self.session_factory() as s:
            q = update(Photo).where(*recheck_eligible(), Photo.recheck_state.is_distinct_from(PENDING))
            if only_unchecked:
                q = q.where(Photo.rechecked_at.is_(None))
            count = s.execute(q.values(recheck_state=PENDING)).rowcount
            s.commit()
        self.notify()
        return count or 0

    def cancel(self) -> int:
        with self.session_factory() as s:
            count = s.execute(update(Photo).where(Photo.recheck_state == PENDING).values(recheck_state=None)).rowcount
            s.commit()
        return count or 0
