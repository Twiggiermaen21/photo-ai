"""Punkt wejścia: `uvicorn app.main:app --host 127.0.0.1` (z katalogu backend/)."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import Depends, FastAPI, Request
from fastapi.staticfiles import StaticFiles

from . import settings_registry
from .api import archives, browse, duplicates, finish, library, persons, photos, pipeline, printing, recheck, review, settings as settings_api, stats, videos
from .api.deps import API_TOKEN_HEADER, require_token
from .config import Settings, load_settings
from .db import create_db_engine, create_session_factory, init_db
from .services import legacy_paths
from .worker.pipeline import Pipeline

log = logging.getLogger("app")

# CSP tylko dla UI (Swagger pod /docs ładuje skrypty z CDN).
_UI_CSP = (
    "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; "
    "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)
_NON_UI_PREFIXES = ("/api", "/docs", "/redoc", "/openapi.json")


def create_app(settings: Optional[Settings] = None, **pipeline_overrides) -> FastAPI:
    """`pipeline_overrides` (klienci AI, silnik twarzy) służą testom."""
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.ensure_dirs()
        app.state.api_token = settings.resolve_api_token()
        if not settings.api_token:
            log.info("Token API (nagłówek %s) jest w pliku %s", API_TOKEN_HEADER, settings.api_token_file)
        engine = create_db_engine(settings.database_url)
        init_db(engine)
        session_factory = create_session_factory(engine)
        # Ustawienia zmienione w aplikacji (strona Ustawienia) mają pierwszeństwo przed .env.
        with session_factory() as session:
            legacy_paths.migrate(session, settings.roots)  # stary Docker: /mnt/zdjecia -> /host/...
            overrides = settings_registry.load_overrides(session)
        current = settings_registry.apply(settings, overrides)
        if overrides:
            log.info("Ustawienia z bazy (zmienione w aplikacji): %s", ", ".join(sorted(overrides)))
        pipeline = Pipeline(current, session_factory, **pipeline_overrides)
        app.state.base_settings = settings
        app.state.settings = current
        app.state.session_factory = session_factory
        app.state.pipeline = pipeline
        await pipeline.start()
        try:
            yield
        finally:
            await pipeline.stop()
            engine.dispose()

    app = FastAPI(title="Photo AI – porządkowanie zdjęć", version="0.1.0", lifespan=lifespan)
    protected = [Depends(require_token)]
    for module in (archives, browse, photos, duplicates, pipeline, review, recheck, printing, videos, library, finish, persons, stats, settings_api):
        app.include_router(module.router, prefix="/api", dependencies=protected)
    app.include_router(stats.public_router, prefix="/api")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if not request.url.path.startswith(_NON_UI_PREFIXES):
            response.headers.setdefault("Content-Security-Policy", _UI_CSP)
        return response

    # Zbudowany frontend pod "/" – montowany na końcu, więc /api/* ma pierwszeństwo.
    if settings.frontend_dir is not None:
        app.mount("/", StaticFiles(directory=settings.frontend_dir, html=True), name="frontend")
    return app


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
app = create_app()
