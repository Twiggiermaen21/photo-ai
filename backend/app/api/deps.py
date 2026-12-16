from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy.orm import Session

from ..worker.ingest import IngestWorker


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


def get_worker(request: Request) -> IngestWorker:
    return request.app.state.worker
