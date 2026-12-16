"""Etap 3: nazwa folderu z lokalizacji (GPS, offline) albo ze scenerii (dokładny VLM)."""
from __future__ import annotations

import logging
import re
import threading
import unicodedata
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

log = logging.getLogger(__name__)

# Stały słownik folderów – spójne nazwy zamiast setek wariantów od modelu.
SCENE_FOLDERS = (
    "plaza", "morze", "gory", "jezioro", "las", "park", "wies", "miasto", "zabytki",
    "wnetrze", "dom", "impreza", "koncert", "sport", "jedzenie", "zwierzeta", "droga", "inne",
)
SceneFolder = Literal[
    "plaza", "morze", "gory", "jezioro", "las", "park", "wies", "miasto", "zabytki",
    "wnetrze", "dom", "impreza", "koncert", "sport", "jedzenie", "zwierzeta", "droga", "inne",
]

SCENE_SYSTEM = (
    "You describe the setting of personal photos so they can be sorted into folders. Answer only with JSON."
)

SCENE_PROMPT = f"""Where was this photo taken? Pick the single best folder for its setting from this list:
{", ".join(SCENE_FOLDERS)}
(plaza = beach, gory = mountains, wies = countryside, wnetrze = indoors in general, dom = home,
impreza = party/celebration, zabytki = monuments/old town, droga = road trip/transport, inne = none fits).
Return JSON: {{"folder_name": one of the list, "description": "max 10 words in Polish"}}"""


class SceneAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    folder_name: SceneFolder
    description: str = Field(max_length=300)


def safe_folder_name(text: str, max_len: int = 40) -> str:
    """Nazwa bezpieczna dla systemu plików: ASCII, małe litery, cyfry i podkreślenia."""
    text = text.replace("ł", "l").replace("Ł", "L")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return text[:max_len].rstrip("_") or "inne"


_geocoder_lock = threading.Lock()
_geocoder_failed = False


def place_from_gps(lat: float, lon: float) -> Optional[str]:
    """Najbliższa miejscowość z bazy GeoNames (offline, pakiet reverse_geocoder)."""
    global _geocoder_failed
    if _geocoder_failed:
        return None
    try:
        import reverse_geocoder

        with _geocoder_lock:  # pierwsze wywołanie ładuje bazę (~1 s); biblioteka nie jest wątkowo bezpieczna
            result = reverse_geocoder.search([(lat, lon)], mode=1, verbose=False)
    except Exception as exc:  # brak pakietu / danych
        _geocoder_failed = True
        log.warning("Odwrotne geokodowanie niedostępne (%s) – foldery GPS będą nazwane współrzędnymi", exc)
        return None
    name = result[0].get("name") if result else None
    return safe_folder_name(name) if name else None


def gps_folder(lat: float, lon: float) -> str:
    return place_from_gps(lat, lon) or safe_folder_name(f"gps_{lat:.2f}_{lon:.2f}")
