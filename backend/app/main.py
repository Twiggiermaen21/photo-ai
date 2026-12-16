"""Punkt wejścia: `uvicorn app.main:app --host 127.0.0.1` (z katalogu backend/)."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI

from .api import archives, photos, stats
from .config import Settings, load_settings
from .db import create_db_engine, create_session_factory, init_db
from .worker.ingest import IngestWorker


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.ensure_dirs()
        engine = create_db_engine(settings.database_url)
        init_db(engine)
        session_factory = create_session_factory(engine)
        worker = IngestWorker(settings, session_factory)
        app.state.settings = settings
        app.state.session_factory = session_factory
        app.state.worker = worker
        await worker.start()
        try:
            yield
        finally:
            await worker.stop()
            engine.dispose()

    app = FastAPI(title="Photo AI – porządkowanie zdjęć", version="0.1.0", lifespan=lifespan)
    for module in (archives, photos, stats):
        app.include_router(module.router, prefix="/api")
    return app


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
app = create_app()
