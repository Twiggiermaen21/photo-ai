"""Fałszywy serwer zgodny z OpenAI (/v1/chat/completions) do testów Etapów 2 i 3.

Decyzja zależy od dominującego koloru obrazu:
  zielony -> PHOTO, czerwony -> SCREENSHOT_CHAT, niebieski -> DOCUMENT_NOTE,
  szary (R≈G≈B) -> odpowiedź, która nie jest JSON-em.
"""
from __future__ import annotations

import base64
import io
import socket
import threading
import time
from dataclasses import dataclass, field

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from PIL import Image, ImageStat


@dataclass
class FakeVLMState:
    fail_next: int = 0                  # ile kolejnych żądań ma dostać HTTP 503
    requests: list[dict] = field(default_factory=list)
    image_sizes: list[tuple[str, tuple[int, int]]] = field(default_factory=list)  # (model, rozmiar)
    models: list[str] = field(default_factory=lambda: ["qwen2.5-vl-3b-instruct", "qwen2.5-vl-7b-instruct"])


def _classify(img: Image.Image) -> str | None:
    r, g, b = ImageStat.Stat(img.convert("RGB")).mean
    if max(r, g, b) - min(r, g, b) < 25:
        return None
    return {0: "SCREENSHOT_CHAT", 1: "PHOTO", 2: "DOCUMENT_NOTE"}[max(range(3), key=lambda i: (r, g, b)[i])]


def create_fake_app(state: FakeVLMState) -> FastAPI:
    app = FastAPI()

    @app.get("/v1/models")
    async def models():
        return {"object": "list", "data": [{"id": m, "object": "model"} for m in state.models]}

    @app.post("/v1/chat/completions")
    async def completions(request: Request):
        body = await request.json()
        state.requests.append(body)
        if state.fail_next > 0:
            state.fail_next -= 1
            return JSONResponse({"error": {"message": "przeciążony"}}, status_code=503)

        url = body["messages"][1]["content"][1]["image_url"]["url"]
        img = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
        state.image_sizes.append((body["model"], img.size))
        schema_name = body.get("response_format", {}).get("json_schema", {}).get("name")
        category = _classify(img)
        if category is None:
            content = "Nie wiem, co to jest."
        elif schema_name == "scene":
            content = '<think>analiza</think>```json\n{"folder_name": "gory", "description": "szczyty w chmurach"}\n```'
        elif schema_name == "recheck" and category == "PHOTO" and sum(ImageStat.Stat(img.convert("L")).mean) > 170:
            # drugi przegląd: bardzo jasne „zdjęcie”, które odsiew przepuścił -> biała kartka
            content = '{"category": "DOCUMENT_NOTE", "confidence": 0.95, "reason": "biała kartka"}'
        else:
            content = f'{{"category": "{category}", "confidence": 0.9, "reason": "test"}}'
        return {
            "id": "cmpl-test",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": body["model"],
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
        }

    return app


class AppServer:
    """Dowolna aplikacja ASGI na uvicornie w wątku – na wolnym albo wskazanym porcie."""

    def __init__(self, app, port: int | None = None) -> None:
        if port is None:
            port = free_port()
        self.port = port
        config = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning", lifespan="on")
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)

    def __enter__(self):
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("Serwer testowy nie wystartował")
            time.sleep(0.02)
        return self

    def __exit__(self, *exc) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=10)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeVLMServer(AppServer):
    def __init__(self) -> None:
        self.state = FakeVLMState()
        super().__init__(create_fake_app(self.state))
