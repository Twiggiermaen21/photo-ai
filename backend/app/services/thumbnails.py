"""Podglądy JPEG dla UI. Adresowane SHA-256 pliku, więc nie trzeba ich unieważniać."""
from __future__ import annotations

import os
import uuid
from pathlib import Path

from PIL import Image, ImageOps

from . import imaging  # noqa: F401  – rejestruje obsługę HEIC

# 320 – siatka, 1280 – panel szczegółów, 2048 – pełnoekranowa przeglądarka (z powiększeniem)
THUMBNAIL_SIZES = (320, 1280, 2048)


def thumbnail_path(root: Path, sha256: str, size: int) -> Path:
    return root / str(size) / sha256[:2] / f"{sha256}.jpg"


def ensure_thumbnail(source: Path, target: Path, size: int) -> Path:
    if target.is_file():
        return target
    with Image.open(source) as img:
        img.draft("RGB", (size, size))
        img = ImageOps.exif_transpose(img)
        img.thumbnail((size, size), Image.LANCZOS)
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            background = Image.new("RGB", img.size, (255, 255, 255))
            background.paste(img, mask=img.getchannel("A"))
            img = background
        elif img.mode != "RGB":
            img = img.convert("RGB")
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f"{target.stem}.{uuid.uuid4().hex}.tmp")
        img.save(tmp, "JPEG", quality=82 if size <= 1280 else 88, optimize=True)
    os.replace(tmp, target)  # atomowo – równoległe żądania nie widzą połowy pliku
    return target
