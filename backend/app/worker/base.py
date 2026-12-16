"""Wspólna pętla etapu przetwarzania: pauza, budzenie, przerwa po utracie AI, odporność na błędy."""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import TYPE_CHECKING, Optional

from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings
from ..services.vlm import AIUnavailable

if TYPE_CHECKING:
    from .pipeline import Pipeline

log = logging.getLogger(__name__)


class StageStopped(Exception):
    """Etap zatrzymany (wyłączanie aplikacji) w trakcie pracy w wątku."""


class BackgroundStage:
    name = "stage"
    idle_poll_s = 5.0      # co ile sprawdzać kolejkę, gdy nikt nie budzi
    error_backoff_s = 5.0

    def __init__(self, settings: Settings, session_factory: sessionmaker[Session], pipeline: "Pipeline"):
        self.settings = settings
        self.session_factory = session_factory
        self.pipeline = pipeline
        self.enabled = True
        self.current: Optional[str] = None       # aktualnie przetwarzany plik (dla UI)
        self.last_error: Optional[str] = None
        self.offline_until: Optional[float] = None  # time.time(), do kiedy czekamy na serwer AI
        self._stop = threading.Event()
        self._wake: Optional[asyncio.Event] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._task: Optional[asyncio.Task] = None

    # --- cykl życia ----------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def busy(self) -> bool:
        return self.current is not None

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        self._stop.clear()
        await self.on_start()
        if self.enabled:
            self._task = asyncio.create_task(self._run(), name=f"stage-{self.name}")

    # Czy wolno przerwać czekanie na bieżący krok (np. żądanie do AI) przy restarcie etapu.
    # Etap rozpakowania pracuje w wątkach na plikach – musi dojść do checkpoint().
    cancellable = True

    async def stop(self, grace_s: Optional[float] = None) -> None:
        """Zatrzymuje etap. grace_s: po tylu sekundach przerwij czekanie na bieżące żądanie
        (gdy etap na to pozwala) – zmiana ustawień nie czeka 3 minut na odpowiedź AI."""
        self._stop.set()
        self.notify()
        if self._task:
            if grace_s is not None and self.cancellable:
                done, _ = await asyncio.wait({self._task}, timeout=grace_s)
                if not done:
                    self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                log.info("Etap %s: przerwano bieżące żądanie (restart etapu)", self.name)
        self.current = None
        await self.on_stop()

    def notify(self) -> None:
        """Budzi etap; bezpieczne do wywołania z dowolnego wątku."""
        if self._loop and self._wake and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._wake.set)

    async def _sleep(self, seconds: float) -> None:
        """Czeka `seconds` albo do notify()/stop()."""
        assert self._wake is not None
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    async def _run(self) -> None:
        assert self._wake is not None
        while not self._stop.is_set():
            if self.pipeline.paused:
                self._wake.clear()
                await self._sleep(self.idle_poll_s)
                continue
            self._wake.clear()  # przed sprawdzeniem kolejki – żeby nie zgubić notify()
            try:
                worked = await self.step()
                self.current = None
                if worked:
                    self.last_error = None
                    self.offline_until = None
            except StageStopped:
                break
            except AIUnavailable as exc:
                self.current = None
                self.last_error = str(exc)
                cooldown = self.settings.ai_offline_cooldown_s
                self.offline_until = time.time() + cooldown
                log.warning("Etap %s: AI niedostępne, ponowię za %.0fs (%s)", self.name, cooldown, exc)
                await self._sleep(cooldown)
                continue
            except Exception as exc:  # nie pozwól, by jeden błąd zabił etap
                self.current = None
                self.last_error = f"{type(exc).__name__}: {exc}"[:500]
                log.exception("Etap %s: nieoczekiwany błąd", self.name)
                await self._sleep(self.error_backoff_s)
                continue
            if not worked:
                await self._sleep(self.idle_poll_s)

    # --- do nadpisania -------------------------------------------------------
    async def on_start(self) -> None:
        pass

    async def on_stop(self) -> None:
        pass

    async def step(self) -> bool:
        """Przetwarza porcję pracy; zwraca False, gdy kolejka jest pusta."""
        raise NotImplementedError

    # --- pomocnicze dla kodu w wątkach ---------------------------------------
    def checkpoint(self) -> None:
        """Wywoływane między plikami w wątku: respektuje pauzę i zatrzymanie."""
        while self.pipeline.paused and not self._stop.is_set():
            time.sleep(0.25)
        if self._stop.is_set():
            raise StageStopped()
