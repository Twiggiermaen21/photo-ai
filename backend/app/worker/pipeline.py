"""Orkiestracja trzech etapów + trwała pauza. Stan pracy jest w bazie, więc restart niczego nie gubi."""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings
from ..models import AppState
from ..services.faces import FaceDetector
from ..services.vlm import VisionClient
from .analysis import AnalysisWorker
from .base import BackgroundStage
from .ingest import IngestWorker
from .triage import TriageWorker

log = logging.getLogger(__name__)

PAUSED_KEY = "paused"


class Pipeline:
    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        *,
        triage_client: Optional[VisionClient] = None,
        analysis_client: Optional[VisionClient] = None,
        face_engine: Optional[FaceDetector] = None,
    ):
        self.settings = settings
        self.session_factory = session_factory
        self._paused = False
        self.ingest = IngestWorker(settings, session_factory, self)
        self.triage = TriageWorker(settings, session_factory, self, client=triage_client)
        self.analysis = AnalysisWorker(
            settings, session_factory, self, client=analysis_client, face_engine=face_engine
        )

    @property
    def stages(self) -> dict[str, BackgroundStage]:
        return {"ingest": self.ingest, "triage": self.triage, "analysis": self.analysis}

    @property
    def paused(self) -> bool:
        return self._paused

    def _load_paused(self) -> bool:
        with self.session_factory() as s:
            state = s.get(AppState, PAUSED_KEY)
            return state is not None and state.value == "1"

    def set_paused(self, paused: bool) -> None:
        with self.session_factory() as s:
            s.merge(AppState(key=PAUSED_KEY, value="1" if paused else "0"))
            s.commit()
        self._paused = paused
        log.info("Przetwarzanie %s", "wstrzymane" if paused else "wznowione")
        if not paused:
            self.notify()

    async def start(self) -> None:
        self._paused = await asyncio.to_thread(self._load_paused)
        for stage in self.stages.values():
            await stage.start()

    async def stop(self) -> None:
        # Zatrzymujemy równolegle – etap czekający na AI nie blokuje pozostałych.
        await asyncio.gather(*(stage.stop() for stage in self.stages.values()))

    def notify(self, stage: Optional[str] = None) -> None:
        targets = [self.stages[stage]] if stage else list(self.stages.values())
        for s in targets:
            s.notify()
