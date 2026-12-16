from __future__ import annotations

import secrets
from collections.abc import Iterator
from typing import Optional

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import APIKeyHeader
from sqlalchemy.orm import Session

from ..config import Settings
from ..worker.pipeline import Pipeline

API_TOKEN_HEADER = "X-API-Token"

# Własny nagłówek wymusza w przeglądarce preflight CORS (którego API nie akceptuje),
# więc obca strona nie wywoła endpointów – nawet nie znając tokenu (CSRF, DNS rebinding).
_token_header = APIKeyHeader(name=API_TOKEN_HEADER, auto_error=False, description="Token z PHOTOAI_API_TOKEN lub data/api_token")


def require_token(request: Request, token: Optional[str] = Depends(_token_header)) -> None:
    expected: str = request.app.state.api_token
    if not token or not secrets.compare_digest(token.encode(), expected.encode()):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            f"Brak lub nieprawidłowy nagłówek {API_TOKEN_HEADER}",
            headers={"WWW-Authenticate": API_TOKEN_HEADER},
        )


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


def get_pipeline(request: Request) -> Pipeline:
    return request.app.state.pipeline


def get_settings(request: Request) -> Settings:
    return request.app.state.settings
