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
from .recheck import RecheckWorker
from .triage import TriageWorker
from .videos import VideoWorker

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
        recheck_client: Optional[VisionClient] = None,
    ):
        self.settings = settings
        self.session_factory = session_factory
        self._paused = False
        self._overrides = {
            "triage_client": triage_client,
            "analysis_client": analysis_client,
            "recheck_client": recheck_client or analysis_client,
            "face_engine": face_engine,
        }
        self._reconfigure_lock = asyncio.Lock()
        self.ingest: IngestWorker = self._build("ingest", settings)
        self.triage: TriageWorker = self._build("triage", settings)
        self.analysis: AnalysisWorker = self._build("analysis", settings)
        self.recheck: RecheckWorker = self._build("recheck", settings)
        self.videos: VideoWorker = self._build("videos", settings)

    def _build(self, name: str, settings: Settings):
        o = self._overrides
        if name == "ingest":
            return IngestWorker(settings, self.session_factory, self)
        if name == "videos":
            return VideoWorker(settings, self.session_factory, self)
        if name == "recheck":
            return RecheckWorker(settings, self.session_factory, self, client=o["recheck_client"])
        if name == "triage":
            return TriageWorker(settings, self.session_factory, self, client=o["triage_client"])
        return AnalysisWorker(
            settings, self.session_factory, self, client=o["analysis_client"], face_engine=o["face_engine"]
        )

    async def reconfigure(self, settings: Settings, stages: set[str]) -> None:
        """Nowe ustawienia: restart tylko etapów, których dotyczą. Stan pracy jest w bazie,
        więc przerwany krok po prostu wykona się jeszcze raz."""
        async with self._reconfigure_lock:
            self.settings = settings
            for name in self.stages:
                stage = self.stages[name]
                if name not in stages:
                    stage.settings = settings  # bez restartu – etap czyta ustawienia na bieżąco
                    continue
                await stage.stop(grace_s=5.0)
                new = self._build(name, settings)
                setattr(self, name, new)
                await new.start()
                log.info("Etap %s uruchomiony ponownie z nowymi ustawieniami", name)

    @property
    def stages(self) -> dict[str, BackgroundStage]:
        return {"ingest": self.ingest, "triage": self.triage, "analysis": self.analysis, "recheck": self.recheck, "videos": self.videos}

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
