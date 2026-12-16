"""Etap 2: szybki model VLM odsiewa zrzuty ekranu, dokumenty i memy."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..models import Category

TRIAGE_SYSTEM = (
    "You are an image triage assistant for a personal photo archive. "
    "You classify each image into exactly one category and answer only with JSON."
)

TRIAGE_PROMPT = """Classify this image into exactly one category:

- PHOTO: a real camera photograph – people, pets, landscapes, places, events, objects in the real world.
- SCREENSHOT_CHAT: a screenshot of a phone or computer screen, especially chat apps (Messenger, WhatsApp, SMS), social media or app UI.
- DOCUMENT_NOTE: a photo or scan of paper or text: notes, receipts, invoices, documents, whiteboards, printed or web pages, also blank or almost empty sheets of paper.
- MEME_OTHER: memes, internet graphics, wallpapers, illustrations, stickers or other non-photographic images; also accidental shots with nothing recognizable (pocket photos, all black or all white, extreme blur).

If a real photo merely contains some text (e.g. a street sign), it is still PHOTO.
Return JSON: {"category": ..., "confidence": 0.0-1.0, "reason": "max 8 words, in Polish"}"""


class TriageAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Literal["PHOTO", "SCREENSHOT_CHAT", "DOCUMENT_NOTE", "MEME_OTHER"]
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(max_length=200)

    @property
    def as_category(self) -> Category:
        return Category(self.category)
