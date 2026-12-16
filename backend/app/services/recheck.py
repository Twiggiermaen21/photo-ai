"""Drugi przegląd: zdjęcia uznane za dobre jeszcze raz przez model, tym razem nastawiony na śmieci."""
from __future__ import annotations

RECHECK_SYSTEM = (
    "You are a strict quality checker for a personal photo archive. Your job is to find junk that slipped "
    "through an earlier filter. Answer only with JSON."
)

RECHECK_PROMPT = """This image is in the "good photos" folder of a family photo archive. Check carefully whether it is actually junk.

Junk categories:
- SCREENSHOT_CHAT: any screenshot of a phone or computer screen – chats (Messenger, WhatsApp, SMS, Instagram, Facebook), app or website UI, settings, maps, games, notifications, also a photo taken of a screen or monitor.
- DOCUMENT_NOTE: paper and text – notes, receipts, invoices, forms, tickets, documents, book or printed pages, whiteboards, labels; also blank or almost blank sheets of paper and plain white walls or surfaces.
- MEME_OTHER: memes, images dominated by large text or captions, posters, quotes, internet graphics, wallpapers, logos, illustrations, stickers; also empty or accidental shots – almost uniform white, black or grey frames, pocket photos, extreme blur, a finger over the lens.

Otherwise answer PHOTO: a real camera photograph of people, animals, places, events or objects. A real photo that only contains some text (a street sign, a shop front, a birthday cake) is still PHOTO.

Return JSON: {"category": ..., "confidence": 0.0-1.0, "reason": "max 8 words, in Polish"}
"confidence" is how sure you are about the chosen category."""
