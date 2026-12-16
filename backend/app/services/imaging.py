"""Analiza pojedynczego pliku: SHA-256, pHash, wymiary i EXIF (data, GPS, aparat)."""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import imagehash
from PIL import Image, ImageOps

try:  # obsługa HEIC/HEIF (zdjęcia z iPhone'a), jeśli pakiet jest zainstalowany
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:  # pragma: no cover
    pass

# Tagi EXIF
_IFD_EXIF = 0x8769
_IFD_GPS = 0x8825
_TAG_MAKE, _TAG_MODEL, _TAG_ORIENTATION, _TAG_DATETIME = 0x010F, 0x0110, 0x0112, 0x0132
_TAG_DT_ORIGINAL, _TAG_DT_DIGITIZED = 0x9003, 0x9004
_GPS_LAT_REF, _GPS_LAT, _GPS_LON_REF, _GPS_LON, _GPS_ALT_REF, _GPS_ALT = 1, 2, 3, 4, 5, 6

_DATE_FORMATS = ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M", "%Y/%m/%d %H:%M:%S")


@dataclass
class FileAnalysis:
    sha256: str
    file_size: int
    phash: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    taken_at: Optional[datetime] = None
    gps_latitude: Optional[float] = None
    gps_longitude: Optional[float] = None
    gps_altitude: Optional[float] = None
    camera_make: Optional[str] = None
    camera_model: Optional[str] = None
    error: Optional[str] = None


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()


def phash_distance(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def _text(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    value = str(value).replace("\x00", "").strip()
    return value or None


def parse_exif_datetime(value: Any) -> Optional[datetime]:
    text = _text(value)
    if not text or text.startswith("0000"):
        return None
    text = text[:19]
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _num(value: Any) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


def _dms_to_degrees(dms: Any, ref: Any) -> Optional[float]:
    try:
        d, m, s = (_num(x) for x in dms)
    except (TypeError, ValueError):
        return None
    if d is None or m is None or s is None:
        return None
    deg = d + m / 60 + s / 3600
    return -deg if _text(ref) in ("S", "W") else deg


def parse_gps(gps: dict) -> tuple[Optional[float], Optional[float], Optional[float]]:
    if not gps:
        return None, None, None
    lat = _dms_to_degrees(gps.get(_GPS_LAT), gps.get(_GPS_LAT_REF)) if _GPS_LAT in gps else None
    lon = _dms_to_degrees(gps.get(_GPS_LON), gps.get(_GPS_LON_REF)) if _GPS_LON in gps else None
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        lat = lon = None  # 0,0 to typowy zapis "brak fixa"
    alt = _num(gps.get(_GPS_ALT)) if _GPS_ALT in gps else None
    if alt is not None:
        ref = gps.get(_GPS_ALT_REF)
        if ref in (1, b"\x01"):
            alt = -alt
    return lat, lon, alt


def analyze_file(path: Path) -> FileAnalysis:
    """Liczy SHA-256 zawsze; pHash/EXIF tylko gdy obraz da się zdekodować."""
    result = FileAnalysis(sha256=sha256_file(path), file_size=path.stat().st_size)
    try:
        with Image.open(path) as img:
            # Pliki wieloklatkowe: NIE wywołujemy seek(). pillow-heif otwiera HEIC od razu na
            # klatce głównej (primary_index – np. zdjęcie z serii / Live Photo), a dla
            # MPO/GIF/TIFF klatka 0 jest obrazem głównym. Wszystko poniżej dotyczy tej klatki.
            exif = img.getexif()
            exif_ifd = exif.get_ifd(_IFD_EXIF)
            width, height = img.size
            if exif.get(_TAG_ORIENTATION) in (5, 6, 7, 8):
                width, height = height, width
            result.width, result.height = width, height
            result.taken_at = (
                parse_exif_datetime(exif_ifd.get(_TAG_DT_ORIGINAL))
                or parse_exif_datetime(exif_ifd.get(_TAG_DT_DIGITIZED))
                or parse_exif_datetime(exif.get(_TAG_DATETIME))
            )
            result.gps_latitude, result.gps_longitude, result.gps_altitude = parse_gps(exif.get_ifd(_IFD_GPS))
            result.camera_make = _text(exif.get(_TAG_MAKE))
            result.camera_model = _text(exif.get(_TAG_MODEL))

            # pHash liczony na obrazie w orientacji wyświetlania, żeby obrócona
            # kopia (piksele vs. tag Orientation) dawała ten sam hash.
            img.draft("RGB", (512, 512))  # JPEG: szybkie dekodowanie w obniżonej rozdzielczości
            result.phash = str(imagehash.phash(ImageOps.exif_transpose(img)))
    except Exception as exc:  # uszkodzony / nieobsługiwany obraz
        result.error = f"{type(exc).__name__}: {exc}"[:500]
    return result
