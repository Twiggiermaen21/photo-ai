"""Strona Ustawienia: odczyt, zapis do bazy i sprawdzanie połączenia z serwerami AI."""
from __future__ import annotations

import os
import re
from typing import Any, Literal, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field as PydField
from sqlalchemy.orm import Session

from .. import settings_registry as reg
from ..config import AIEndpoint, Settings
from ..worker.pipeline import Pipeline
from .deps import get_pipeline, get_session

router = APIRouter(prefix="/settings", tags=["settings"])

# Wartości, których nie da się zmienić w aplikacji – bez nich nie wystartuje albo ustawia je Docker.
ENV_ONLY = (
    ("PHOTOAI_DATABASE_URL", "Adres bazy danych", "Baza, w której zapisują się też te ustawienia."),
    ("PHOTOAI_DATA_DIR", "Katalog danych aplikacji", "Podglądy zdjęć i token API."),
    ("PHOTOAI_API_TOKEN", "Token API", "Hasło do tej strony. Pusty = losowy, zapisany w pliku api_token."),
    ("PHOTOS_DIR", "Katalogi z ZIP-ami (Docker)", "Kilka po przecinku. Docker udostępnia programowi /media, /home i /mnt tylko do odczytu."),
    ("OUTPUT_DIR", "Katalog wyników (Docker)", "Montowany w kontenerze jako /mnt/wyniki."),
    ("APP_BIND / APP_PORT", "Adres i port strony (Docker)", "Domyślnie 127.0.0.1:8473."),
)


class SettingsUpdate(BaseModel):
    changes: dict[str, Any] = PydField(default_factory=dict)
    reset: list[str] = PydField(default_factory=list)


class ConnectionTest(BaseModel):
    target: Literal["triage", "analysis", "faces"]
    host: str
    port: int
    model: Optional[str] = None
    # None = użyj zapisanego klucza (pole sekretne w UI jest puste, dopóki go nie zmienisz)
    api_key: Optional[str] = None


def _mask_url(url: str) -> str:
    return re.sub(r"(://[^:/@]+:)[^@]*@", r"\1•••@", url)


def _env_only(settings: Settings) -> list[dict[str, str]]:
    no_docker = "nie dotyczy (bez Dockera)"
    bind, port = os.environ.get("APP_BIND"), os.environ.get("APP_PORT")
    values = {
        "PHOTOAI_DATABASE_URL": _mask_url(settings.database_url),
        "PHOTOAI_DATA_DIR": str(settings.data_dir),
        "PHOTOAI_API_TOKEN": "ustawiony w .env" if settings.api_token else str(settings.api_token_file),
        "PHOTOS_DIR": os.environ.get("PHOTOS_DIR") or no_docker,
        "OUTPUT_DIR": os.environ.get("OUTPUT_DIR") or no_docker,
        "APP_BIND / APP_PORT": f"{bind}:{port}" if bind and port else no_docker,
    }
    return [{"env": env, "label": label, "help": help, "value": values[env]} for env, label, help in ENV_ONLY]


def _describe(request: Request, session: Session) -> dict[str, Any]:
    base: Settings = request.app.state.base_settings
    current: Settings = request.app.state.settings
    overrides = reg.load_overrides(session)
    return {
        "groups": [{"id": g, "label": label, "help": help} for g, label, help in reg.GROUPS],
        "fields": reg.describe(base, current, overrides),
        "env_only": _env_only(base),
    }


@router.get("")
def read_settings(request: Request, session: Session = Depends(get_session)) -> dict[str, Any]:
    """Wszystkie ustawienia z wartością i źródłem: app (zmienione tutaj), env (.env) albo default."""
    return _describe(request, session)


@router.put("")
async def update_settings(
    body: SettingsUpdate,
    request: Request,
    session: Session = Depends(get_session),
    pipeline: Pipeline = Depends(get_pipeline),
) -> dict[str, Any]:
    """Zapisuje zmiany w bazie i od razu je stosuje. Restartuje tylko etapy, których dotyczą."""
    errors: dict[str, str] = {}
    parsed: dict[str, Any] = {}
    for key in [*body.changes, *body.reset]:
        if key not in reg.BY_KEY:
            errors[key] = "Nieznane ustawienie"
    for key, raw in body.changes.items():
        if key in errors or key in body.reset:
            continue
        try:
            parsed[key] = reg.parse(reg.BY_KEY[key], raw)
        except ValueError as exc:
            errors[key] = str(exc)
    if (out := parsed.get("output_dir")) is not None and (reason := reg.check_writable(out)):
        errors["output_dir"] = reason
    if errors:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, {"message": "Popraw zaznaczone pola", "errors": errors})

    base: Settings = request.app.state.base_settings
    old: Settings = request.app.state.settings
    reg.save(session, parsed, body.reset)
    new = reg.apply(base, reg.load_overrides(session))

    changed = [f for f in reg.FIELDS if reg.get_value(old, f.key) != reg.get_value(new, f.key)]
    stages = set().union(*(f.stages for f in changed)) if changed else set()
    request.app.state.settings = new
    await pipeline.reconfigure(new, stages)
    result = _describe(request, session)
    result["changed"] = [f.key for f in changed]
    result["restarted"] = sorted(stages)
    return result


async def _check(test: ConnectionTest, endpoint: AIEndpoint) -> dict[str, Any]:
    url = f"{endpoint.scheme}://{test.host}:{test.port}"
    key = endpoint.api_key if test.api_key is None else test.api_key
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(6.0, connect=4.0)) as client:
            if test.target == "faces":
                health = (await client.get(f"{url}/health")).raise_for_status().json()
                # Pusty POST sprawdza token bez wysyłania zdjęcia: 401 = zły token, 400 = token dobry.
                probe = await client.post(f"{url}/v1/faces", content=b"", headers=headers)
                if probe.status_code == 401:
                    return {"ok": False, "message": "Serwer twarzy odrzucił token. Wpisz ten sam co FACE_SERVER_TOKEN."}
                providers = health.get("providers") or []
                gpu = "CUDAExecutionProvider" in providers
                state = health.get("status")
                if state == "error":
                    return {"ok": False, "message": f"Serwer twarzy nie załadował modelu: {health.get('error')}"}
                if state == "loading":
                    return {"ok": True, "message": "Serwer odpowiada, model jeszcze się ładuje (pierwsze uruchomienie pobiera ~300 MB).",
                            "providers": providers}
                return {
                    "ok": True,
                    "message": f"Serwer twarzy działa ({health.get('model')}, {'GPU' if gpu else 'tylko CPU – wolno'}).",
                    "providers": providers,
                }
            r = await client.get(f"{url}/v1/models", headers=headers)
            if r.status_code in (401, 403):
                return {"ok": False, "message": "Serwer odrzucił klucz API."}
            r.raise_for_status()
            models = [m.get("id") for m in r.json().get("data", []) if isinstance(m, dict) and m.get("id")]
    except httpx.ConnectError:
        return {"ok": False, "message": f"Brak połączenia z {test.host}:{test.port}. Czy serwer działa i port jest otwarty w zaporze?"}
    except httpx.TimeoutException:
        return {"ok": False, "message": f"{test.host}:{test.port} nie odpowiada (przekroczony czas)."}
    except (httpx.HTTPError, ValueError) as exc:
        return {"ok": False, "message": f"Nieoczekiwana odpowiedź serwera: {exc}"[:300]}
    if test.model and test.model not in models:
        return {"ok": False, "message": f"Serwer działa, ale nie ma modelu „{test.model}”. Wybierz jeden z listy.", "models": models}
    return {"ok": True, "message": f"Połączono. Model „{test.model}” jest dostępny." if test.model else "Połączono.", "models": models}


@router.post("/test")
async def test_connection(test: ConnectionTest, request: Request) -> dict[str, Any]:
    """Sprawdza serwer AI z adresem wpisanym w formularzu (jeszcze przed zapisaniem)."""
    field = reg.BY_KEY[f"{test.target}.host"]
    try:
        reg.parse(field, test.host)
        reg.parse(reg.BY_KEY[f"{test.target}.port"], test.port)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    current: Settings = request.app.state.settings
    return await _check(test, getattr(current, test.target))
