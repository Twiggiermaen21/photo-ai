"""Klient modeli Vision-Language w sieci LAN (LM Studio / llama-server, API zgodne z OpenAI)."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import re
from pathlib import Path
from typing import Any, Optional, TypeVar

import openai
from openai import AsyncOpenAI
from PIL import Image, ImageOps
from pydantic import BaseModel, ValidationError

from ..config import AIEndpoint
from . import imaging  # noqa: F401  – rejestruje obsługę HEIC

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class AIUnavailable(Exception):
    """Serwer AI nie odpowiada mimo ponowień (zerwany LAN, wyłączony serwer)."""


class AIBadResponse(Exception):
    """Serwer odpowiedział, ale treść nie jest poprawnym JSON-em wg schematu."""


# Błędy przejściowe – warto ponowić
_TRANSIENT = (
    openai.APIConnectionError,  # obejmuje APITimeoutError
    openai.RateLimitError,
    openai.InternalServerError,
)


def jpeg_bytes(path: Path, max_side: int, quality: int = 85) -> bytes:
    """Zmniejsza obraz w RAM (oryginał nietknięty), uwzględnia orientację EXIF, zwraca JPEG."""
    with Image.open(path) as img:
        img.draft("RGB", (max_side, max_side))
        img = ImageOps.exif_transpose(img)
        img.thumbnail((max_side, max_side), Image.LANCZOS)
        if img.mode != "RGB":
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def encode_image(path: Path, max_side: int, quality: int = 85) -> str:
    """Obraz zmniejszony w RAM jako data URL JPEG (dla modeli VLM)."""
    return "data:image/jpeg;base64," + base64.b64encode(jpeg_bytes(path, max_side, quality)).decode("ascii")


_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def extract_json(text: str) -> Any:
    """JSON z odpowiedzi modelu – także gdy model doda <think>…</think> lub ```json."""
    text = _THINK.sub("", text or "").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            pass
    raise AIBadResponse(f"Odpowiedź nie zawiera JSON-a: {text[:200]!r}")


class VisionClient:
    """Jeden klient na endpoint. Ponawia błędy sieciowe z wykładniczym odstępem."""

    def __init__(self, endpoint: AIEndpoint, retries: int, base_delay_s: float):
        self.endpoint = endpoint
        self.retries = max(1, retries)
        self.base_delay_s = base_delay_s
        # Ponawianie robimy sami (max_retries=0), żeby kontrolować odstępy i logowanie.
        self._client = AsyncOpenAI(
            base_url=endpoint.base_url,
            api_key=endpoint.api_key,
            timeout=endpoint.timeout_s,
            max_retries=0,
        )
        self._semaphore = asyncio.Semaphore(max(1, endpoint.concurrency))
        # Gdy serwer odrzuci response_format=json_schema (HTTP 400), dalej polegamy na prompcie.
        self.schema_supported = True

    async def close(self) -> None:
        await self._client.close()

    async def ask_json(
        self,
        *,
        system: str,
        prompt: str,
        image_data_url: str,
        schema_name: str,
        model: type[T],
        max_tokens: int = 300,
    ) -> T:
        schema = model.model_json_schema()
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": image_data_url}},
                ],
            },
        ]
        response_format = {
            "type": "json_schema",
            "json_schema": {"name": schema_name, "strict": True, "schema": schema},
        }
        content = await self._call(messages, response_format, max_tokens)
        try:
            return model.model_validate(extract_json(content))
        except ValidationError as exc:
            raise AIBadResponse(f"JSON niezgodny ze schematem: {exc.errors()[:2]}") from exc

    async def _call(self, messages, response_format, max_tokens: int) -> str:
        last_exc: Optional[Exception] = None
        for attempt in range(1, self.retries + 1):
            try:
                extra = {"response_format": response_format} if self.schema_supported else {}
                async with self._semaphore:
                    completion = await self._client.chat.completions.create(
                        model=self.endpoint.model,
                        messages=messages,
                        temperature=0,
                        max_tokens=max_tokens,
                        **extra,
                    )
                return completion.choices[0].message.content or ""
            except openai.BadRequestError as exc:
                if self.schema_supported and "response_format" in str(exc.message).lower() + str(exc.body).lower():
                    log.warning("AI %s nie obsługuje json_schema – przechodzę na sam prompt", self.endpoint.base_url)
                    self.schema_supported = False
                    continue
                raise AIUnavailable(f"{self.endpoint.base_url}: HTTP 400: {exc.message}") from exc
            except _TRANSIENT as exc:
                last_exc = exc
                if attempt < self.retries:
                    delay = self.base_delay_s * 2 ** (attempt - 1)
                    log.warning(
                        "AI %s: %s – ponowienie %s/%s za %.0fs",
                        self.endpoint.base_url, type(exc).__name__, attempt, self.retries - 1, delay,
                    )
                    await asyncio.sleep(delay)
            except openai.APIStatusError as exc:  # 4xx – np. zła nazwa modelu; ponawianie nic nie da
                raise AIUnavailable(f"{self.endpoint.base_url}: HTTP {exc.status_code}: {exc.message}") from exc
        raise AIUnavailable(f"{self.endpoint.base_url} nie odpowiada: {last_exc}") from last_exc
