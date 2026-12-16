"""Data, miejsce i parametry filmu bez AI i bez ffmpeg.

Źródła daty, od najpewniejszego:
1. metadane QuickTime z iPhone'a (com.apple.quicktime.creationdate – czas lokalny ze strefą),
2. plik .json z Google Takeout (photoTakenTime, UTC),
3. nazwa pliku z datą i godziną (VID_20190712_143300.mp4, PXL_…, 20190712_143300.mp4 – czas lokalny),
4. czas utworzenia w nagłówku MP4/MOV (mvhd, UTC),
5. sama data z nazwy pliku (np. VID-20190712-WA0001.mp4 z WhatsAppa).
Data modyfikacji wpisu w ZIP-ie nie jest używana: w eksportach (Takeout) to zwykle data eksportu.
GPS: ©xyz (Android, iPhone) albo com.apple.quicktime.location.ISO6709, a gdy ich brak – .json z Takeout.
"""
from __future__ import annotations

import io
import json
import re
import struct
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import BinaryIO, Iterator, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MP4_LIKE = frozenset({".mp4", ".mov", ".m4v", ".3gp", ".3g2"})
MAX_MOOV_BYTES = 64 * 1024 * 1024
_EPOCH_1904 = datetime(1904, 1, 1)
_ISO6709 = re.compile(r"([+-]\d{1,3}(?:\.\d+)?)([+-]\d{1,3}(?:\.\d+)?)")
_DATE_TIME_IN_NAME = re.compile(
    r"(?<!\d)((?:19|20)\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])"
    r"(?:[-_ T]?([01]\d|2[0-3])[-_.:]?([0-5]\d)[-_.:]?([0-5]\d))?"
)


@dataclass
class VideoMeta:
    taken_at: Optional[datetime] = None  # czas lokalny, bez strefy
    date_source: Optional[str] = None    # metadata | google | filename
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    duration_s: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None


def _plausible(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if datetime(1995, 1, 1) <= dt <= datetime.now() + timedelta(days=366) else None


def utc_to_local(dt_utc: datetime, tz_name: str) -> datetime:
    try:
        zone = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return dt_utc
    return dt_utc.replace(tzinfo=timezone.utc).astimezone(zone).replace(tzinfo=None)


def date_from_name(name: str) -> tuple[Optional[datetime], bool]:
    """(data, czy z godziną) z nazwy pliku; (None, False), gdy jej nie ma."""
    for m in _DATE_TIME_IN_NAME.finditer(Path(name).stem):
        y, mo, d, h, mi, s = m.groups()
        try:
            dt = datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(s or 0))
        except ValueError:
            continue
        if _plausible(dt):
            return dt, h is not None
    return None, False


def _gps(text: str) -> tuple[Optional[float], Optional[float]]:
    m = _ISO6709.search(text)
    if not m:
        return None, None
    lat, lon = float(m.group(1)), float(m.group(2))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None, None
    return lat, lon


# --- MP4 / QuickTime -----------------------------------------------------------


def _boxes(f: BinaryIO, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    """(typ, początek treści, koniec) kolejnych pudełek między start i end."""
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        header = f.read(8)
        if len(header) < 8:
            return
        size, kind = struct.unpack(">I4s", header)
        head = 8
        if size == 1:
            big = f.read(8)
            if len(big) < 8:
                return
            size = struct.unpack(">Q", big)[0]
            head = 16
        elif size == 0:
            size = end - pos
        if size < head or pos + size > end:
            return
        yield kind, pos + head, pos + size
        pos += size


def _child(data: io.BytesIO, start: int, end: int, kind: bytes) -> Optional[tuple[int, int]]:
    for k, s, e in _boxes(data, start, end):
        if k == kind:
            return s, e
    return None


def _read(data: io.BytesIO, start: int, end: int) -> bytes:
    data.seek(start)
    return data.read(end - start)


def _parse_meta(data: io.BytesIO, start: int, end: int) -> dict[str, str]:
    """Pary klucz–tekst z pudełka meta (keys + ilst), np. com.apple.quicktime.location.ISO6709."""
    data.seek(start + 4)
    if data.read(4) != b"hdlr":  # w ISO meta jest „pełnym” pudełkiem z 4 bajtami wersji
        start += 4
    keys_box = _child(data, start, end, b"keys")
    ilst = _child(data, start, end, b"ilst")
    if not keys_box or not ilst:
        return {}
    raw = _read(data, *keys_box)
    keys: list[str] = []
    if len(raw) >= 8:
        count = struct.unpack(">I", raw[4:8])[0]
        pos = 8
        for _ in range(min(count, 1000)):
            if pos + 8 > len(raw):
                break
            size = struct.unpack(">I", raw[pos : pos + 4])[0]
            if size < 8:
                break
            keys.append(raw[pos + 8 : pos + size].decode("utf-8", "replace"))
            pos += size
    out: dict[str, str] = {}
    for kind, s, e in _boxes(data, *ilst):
        index = struct.unpack(">I", kind)[0]
        if not 1 <= index <= len(keys):
            continue
        value = _child(data, s, e, b"data")
        if value and value[1] - value[0] > 8:
            out[keys[index - 1]] = _read(data, value[0] + 8, value[1]).decode("utf-8", "replace").strip("\x00 ")
    return out


def _parse_mp4(path: Path, meta: VideoMeta, tz_name: str) -> Optional[datetime]:
    """Uzupełnia meta; zwraca czas z mvhd (lokalny) albo None."""
    with open(path, "rb") as f:
        size = f.seek(0, io.SEEK_END)
        moov = next(((s, e) for k, s, e in _boxes(f, 0, size) if k == b"moov"), None)
        if moov is None or moov[1] - moov[0] > MAX_MOOV_BYTES:
            return None
        f.seek(moov[0])
        data = io.BytesIO(f.read(moov[1] - moov[0]))
    end = len(data.getbuffer())
    mvhd_time = None
    texts: dict[str, str] = {}
    for kind, s, e in _boxes(data, 0, end):
        body = _read(data, s, min(e, s + 120)) if kind in (b"mvhd",) else b""
        if kind == b"mvhd" and len(body) >= 20:
            if body[0] == 1 and len(body) >= 32:
                created, scale, duration = struct.unpack(">Q", body[4:12])[0], *struct.unpack(">IQ", body[20:32])
            else:
                created, scale, duration = struct.unpack(">I", body[4:8])[0], *struct.unpack(">II", body[12:20])
            if scale:
                meta.duration_s = round(duration / scale, 2)
            if created:
                mvhd_time = _plausible(utc_to_local(_EPOCH_1904 + timedelta(seconds=created), tz_name))
        elif kind == b"trak" and meta.width is None:
            tkhd = _child(data, s, e, b"tkhd")
            if tkhd:
                body = _read(data, *tkhd)
                offset = 52 if body[:1] == b"\x01" else 40  # początek macierzy
                if len(body) >= offset + 44:
                    a, b = struct.unpack(">ii", body[offset : offset + 8])
                    w, h = (v >> 16 for v in struct.unpack(">II", body[offset + 36 : offset + 44]))
                    if w and h:
                        rotated = a == 0 and abs(b) == 0x10000  # film z telefonu trzymanego pionowo
                        meta.width, meta.height = (h, w) if rotated else (w, h)
        elif kind == b"udta":
            for k, us, ue in _boxes(data, s, e):
                if k == b"\xa9xyz" and ue - us > 4:
                    texts.setdefault("xyz", _read(data, us + 4, ue).decode("latin-1"))
                elif k == b"meta":
                    texts.update(_parse_meta(data, us, ue))
        elif kind == b"meta":
            texts.update(_parse_meta(data, s, e))

    location = texts.get("com.apple.quicktime.location.ISO6709") or texts.get("xyz")
    if location:
        meta.latitude, meta.longitude = _gps(location)
    created = texts.get("com.apple.quicktime.creationdate")
    if created:
        try:
            local = datetime.fromisoformat(re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", created.replace("Z", "+00:00")))
            local = _plausible(local.replace(tzinfo=None))
            if local:
                meta.taken_at, meta.date_source = local, "metadata"
        except ValueError:
            pass
    return mvhd_time


# --- Google Takeout ------------------------------------------------------------


def takeout_sidecar(video_name: str, json_names: list[str]) -> Optional[str]:
    """Nazwa pliku .json z Takeout opisującego film (w tym samym katalogu ZIP-a)."""
    base = video_name.rsplit("/", 1)[-1]
    best = None
    for name in json_names:
        stem = name.rsplit("/", 1)[-1][:-5]  # bez .json
        if stem == base or stem.startswith(base + "."):
            return name
        # Takeout skraca długie nazwy (np. „…supplemental-metad.json”, nazwa filmu ucięta do ~46 znaków)
        head = stem.split(".supplemental")[0].split(".suppl")[0]
        if len(head) >= 20 and base.startswith(head):
            best = best or name
    return best


def apply_takeout(meta: VideoMeta, raw: bytes, tz_name: str) -> tuple[Optional[datetime], bool]:
    """(czas z Takeout, czy dodano GPS) – czas zwracany osobno, bo priorytet ustala read_video_meta."""
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None, False
    when = None
    try:
        ts = int((doc.get("photoTakenTime") or {}).get("timestamp"))
        when = _plausible(utc_to_local(datetime(1970, 1, 1) + timedelta(seconds=ts), tz_name))
    except (TypeError, ValueError, OverflowError):
        pass
    added = False
    if meta.latitude is None:
        for key in ("geoDataExif", "geoData"):
            geo = doc.get(key) or {}
            lat, lon = geo.get("latitude"), geo.get("longitude")
            if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and (lat, lon) != (0, 0):
                if -90 <= lat <= 90 and -180 <= lon <= 180:
                    meta.latitude, meta.longitude, added = float(lat), float(lon), True
                    break
    return when, added


def read_video_meta(path: Path, name_in_archive: str, tz_name: str, sidecar: Optional[bytes] = None) -> VideoMeta:
    meta = VideoMeta()
    mvhd_time = None
    if path.suffix.lower() in MP4_LIKE:
        try:
            mvhd_time = _parse_mp4(path, meta, tz_name)
        except (OSError, struct.error, ValueError):
            pass
    google_time = apply_takeout(meta, sidecar, tz_name)[0] if sidecar else None
    name_time, has_clock = date_from_name(name_in_archive)
    if meta.taken_at is None:
        for when, source in (
            (google_time, "google"),
            (name_time if has_clock else None, "filename"),
            (mvhd_time, "metadata"),
            (name_time, "filename"),
        ):
            if when is not None:
                meta.taken_at, meta.date_source = when, source
                break
    return meta
