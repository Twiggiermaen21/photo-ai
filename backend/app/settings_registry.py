"""Ustawienia edytowane w aplikacji (strona Ustawienia) i zapisywane w bazie.

Kolejność pierwszeństwa: wartość z bazy (zmieniona w UI) > .env / zmienne środowiska > domyślna.
Nie da się tu zmienić tego, bez czego program nie wystartuje albo co ustawia Docker:
adresu bazy, katalogu danych, tokenu API i zamontowanych katalogów.
"""
from __future__ import annotations

import dataclasses
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import AIEndpoint, Settings
from .models import SettingOverride

GiB = 1024**3


@dataclass(frozen=True)
class Field:
    key: str                     # atrybut Settings, dla AIEndpoint z kropką: "triage.host"
    env: tuple[str, ...]         # zmienne środowiskowe (pierwsza to ta z .env.example)
    label: str
    group: str
    kind: str                    # text | host | int | float | bool | path | paths | secret | model | timezone
    help: str = ""
    min: Optional[float] = None
    max: Optional[float] = None
    unit: Optional[str] = None
    scale: float = 1             # wartość w UI = wartość w Settings / scale (np. bajty -> GiB)
    stages: frozenset[str] = frozenset()  # etapy restartowane po zmianie
    nullable: bool = False

    @property
    def endpoint(self) -> Optional[str]:
        return self.key.split(".")[0] if "." in self.key else None


# Rozpakowanie czyta ustawienia przy każdym archiwum, więc nie trzeba go restartować
# (restart przerwałby rozpakowywanie). Restart dotyczy tylko etapów z klientami AI.
TRI, ANA = frozenset({"triage"}), frozenset({"analysis"})
ANA_REC = ANA | {"recheck"}  # drugi przegląd korzysta z tego samego modelu co sceneria
AI = TRI | ANA_REC

GROUPS = (
    ("files", "Pliki i rozpakowanie", "Zakładka 1: skąd brać archiwa ZIP i gdzie je rozpakowywać."),
    ("triage", "Odsiew śmieci", "Zakładka 2: szybki model VLM w LM Studio / llama-server."),
    ("analysis", "Miejsca i sceneria", "Zakładka 3: dokładny model VLM nazywa scenerię zdjęć bez GPS."),
    ("recheck", "Drugi przegląd", "Zakładka 4: dobre zdjęcia jeszcze raz przez model od scenerii, nastawiony na śmieci."),
    ("videos", "Filmy", "Zakładka 6: filmy z archiwów ZIP, ułożone wg daty i miejsca – bez AI."),
    ("faces", "Twarze i osoby", "Zakładka 3: serwer twarzy (face-server) i grupowanie twarzy w osoby."),
    ("network", "Połączenie z serwerami AI", "Ponawianie, gdy sieć albo serwer AI chwilowo nie odpowiada."),
)


def _endpoint_fields(prefix: str, group: str, stages: frozenset[str], what: str, faces: bool = False) -> list[Field]:
    env = prefix.upper()
    fields = [
        Field(f"{prefix}.host", (f"PHOTOAI_{env}_HOST",), "Adres serwera", group, "host",
              f"Adres IP lub nazwa komputera z {what}, bez http://.", stages=stages),
        Field(f"{prefix}.port", (f"PHOTOAI_{env}_PORT",), "Port", group, "int",
              "LM Studio: 1234, llama-server: 8080, serwer twarzy: 8100." if not faces else "Domyślnie 8100.",
              min=1, max=65535, stages=stages),
    ]
    if faces:
        fields.append(Field(f"{prefix}.api_key", ("PHOTOAI_FACES_TOKEN",), "Token serwera twarzy", group, "secret",
                            "Ten sam co FACE_SERVER_TOKEN na serwerze twarzy.", stages=stages))
    else:
        fields += [
            Field(f"{prefix}.model", (f"PHOTOAI_{env}_MODEL",), "Model", group, "model",
                  "Nazwa dokładnie jak na liście modeli serwera (przycisk „Sprawdź połączenie” ją pokaże).", stages=stages),
            Field(f"{prefix}.api_key", (f"PHOTOAI_{env}_API_KEY", "PHOTOAI_AI_API_KEY"), "Klucz API", group, "secret",
                  "LM Studio i llama-server zwykle go nie sprawdzają.", stages=stages),
        ]
    fields += [
        Field(f"{prefix}.concurrency", (f"PHOTOAI_{env}_CONCURRENCY",), "Równoległe żądania", group, "int",
              "Ile zdjęć naraz wysyłać do serwera.", min=1, max=16, stages=stages),
        Field(f"{prefix}.max_side", (f"PHOTOAI_{env}_MAX_SIDE",), "Rozmiar wysyłanego zdjęcia", group, "int",
              "Dłuższy bok zdjęcia zmniejszonego przed wysłaniem.", min=256, max=4096, unit="px", stages=stages),
        Field(f"{prefix}.timeout_s", (f"PHOTOAI_{env}_TIMEOUT",), "Limit czasu odpowiedzi", group, "float",
              "Po tylu sekundach żądanie jest ponawiane.", min=5, max=1800, unit="s", stages=stages),
    ]
    return fields


FIELDS: tuple[Field, ...] = (
    # --- Pliki i rozpakowanie ---
    Field("browse_roots", ("PHOTOAI_BROWSE_ROOTS", "PHOTOAI_IMPORT_DIRS"), "Katalogi z archiwami ZIP", "files", "paths",
          "Tylko w nich można wybierać ZIP-y w zakładce 1 (jeden katalog w wierszu). Puste = katalog domowy. "
          "W Dockerze program widzi tylko katalog PHOTOS_DIR z .env (z podfolderami); ścieżkę z komputera, "
          "np. /home/ja/Zdjecia/Telefon, sam zamieni na /mnt/zdjecia/Telefon."),
    Field("output_dir", ("PHOTOAI_OUTPUT_DIR",), "Folder wyników", "files", "path",
          "Tu trafią Zdjecia, Kosz, Powtorzenia, Nieczytelne i Posortowane. Puste = folder PhotoAI obok każdego ZIP-a. "
          "Dotyczy archiwów dodanych po zmianie. W Dockerze: folder OUTPUT_DIR z .env albo jego podfolder.", nullable=True),
    Field("helper_dir_name", ("PHOTOAI_HELPER_DIR_NAME",), "Nazwa folderu obok ZIP-ów", "files", "text",
          "Używana, gdy folder wyników jest pusty."),
    Field("phash_threshold", ("PHOTOAI_PHASH_THRESHOLD",), "Czułość wykrywania powtórzeń", "files", "int",
          "Ile bitów pHash mogą się różnić zdjęcia uznane za niemal identyczne. 0 = tylko identyczne obrazy, "
          "więcej = więcej podobnych ujęć trafi do Powtorzenia.", min=0, max=16),
    Field("analysis_threads", ("PHOTOAI_ANALYSIS_THREADS",), "Wątki rozpakowania", "files", "int",
          "Ile zdjęć naraz analizować przy rozpakowaniu. Na słabym laptopie 2.", min=1, max=32),
    Field("max_archive_uncompressed_bytes", ("PHOTOAI_MAX_ARCHIVE_BYTES",), "Limit rozmiaru archiwum", "files", "float",
          "Ochrona przed „zip-bombą”: większe archiwa są odrzucane.", min=0.1, max=10_000, unit="GiB", scale=GiB),
    # --- Odsiew ---
    Field("triage_enabled", ("PHOTOAI_TRIAGE_ENABLED",), "Odsiew włączony", "triage", "bool", stages=TRI),
    *_endpoint_fields("triage", "triage", TRI, "szybkim modelem"),
    Field("triage_max_attempts", ("PHOTOAI_TRIAGE_MAX_ATTEMPTS",), "Próby na zdjęcie", "triage", "int",
          "Ile razy model może odpowiedzieć niepoprawnie, zanim zdjęcie zostanie pominięte.", min=1, max=10),
    # --- Sceneria ---
    Field("analysis_enabled", ("PHOTOAI_ANALYSIS_ENABLED",), "Analiza włączona", "analysis", "bool",
          "Wyłączenie zatrzymuje cały etap 3: miejsca, sceneria i twarze.", stages=ANA),
    *_endpoint_fields("analysis", "analysis", ANA_REC, "dokładnym modelem"),
    # --- Drugi przegląd ---
    Field("recheck_min_confidence", ("PHOTOAI_RECHECK_MIN_CONFIDENCE",), "Pewność potrzebna do kosza", "recheck", "float",
          "Zdjęcie trafia do kosza tylko, gdy model jest co najmniej tak pewny, że to śmieć (0–1). "
          "Większa wartość = mniej pomyłek, ale część śmieci zostanie.", min=0.3, max=1),
    # --- Filmy ---
    Field("videos_enabled", ("PHOTOAI_VIDEOS_ENABLED",), "Szukanie filmów włączone", "videos", "bool",
          "Po rozpakowaniu zdjęć program przeszukuje te same ZIP-y pod kątem filmów.", stages=frozenset({"videos"})),
    Field("timezone", ("PHOTOAI_TIMEZONE",), "Strefa czasowa", "videos", "timezone",
          "Filmy i Google Takeout zapisują czas nagrania w UTC – do folderów miesięcy przeliczam go na tę strefę, "
          "np. Europe/Warsaw. Dotyczy filmów znalezionych po zmianie."),
    # --- Twarze ---
    Field("faces_enabled", ("PHOTOAI_FACES_ENABLED",), "Rozpoznawanie twarzy włączone", "faces", "bool", stages=ANA),
    *_endpoint_fields("faces", "faces", ANA, "serwerem twarzy", faces=True),
    Field("face_min_score", ("PHOTOAI_FACE_MIN_SCORE",), "Minimalna pewność twarzy", "faces", "float",
          "Twarze wykryte z mniejszą pewnością są pomijane (0–1).", min=0, max=1, stages=ANA),
    Field("face_min_size_px", ("PHOTOAI_FACE_MIN_SIZE_PX",), "Minimalny rozmiar twarzy", "faces", "int",
          "Mniejsze twarze (np. przechodnie w tle) są pomijane.", min=0, max=1000, unit="px", stages=ANA),
    Field("face_cluster_eps", ("PHOTOAI_FACE_CLUSTER_EPS",), "Podobieństwo twarzy jednej osoby", "faces", "float",
          "Większa wartość łączy więcej twarzy w jedną osobę (ryzyko pomyłek), mniejsza dzieli osoby. "
          "Zmiana działa przy następnym grupowaniu.", min=0.1, max=1.0),
    Field("face_cluster_min_samples", ("PHOTOAI_FACE_CLUSTER_MIN_SAMPLES",), "Twarzy potrzebnych do osoby", "faces", "int",
          "Od ilu podobnych twarzy powstaje osoba.", min=1, max=50),
    Field("person_min_photos", ("PHOTOAI_PERSON_MIN_PHOTOS",), "Zdjęć do folderu osoby", "faces", "int",
          "Osoba dostaje folder w Posortowane/Osoby od tylu zdjęć.", min=1, max=100),
    # --- Sieć ---
    Field("ai_retries", ("PHOTOAI_AI_RETRIES",), "Próby jednego żądania", "network", "int", min=1, max=10, stages=AI),
    Field("ai_retry_base_delay_s", ("PHOTOAI_AI_RETRY_BASE_DELAY",), "Odstęp między próbami", "network", "float",
          "Rośnie dwukrotnie z każdą próbą.", min=0.1, max=60, unit="s", stages=AI),
    Field("ai_offline_cooldown_s", ("PHOTOAI_AI_OFFLINE_COOLDOWN",), "Przerwa, gdy serwer nie odpowiada", "network", "float",
          "Po tylu sekundach etap spróbuje ponownie.", min=1, max=3600, unit="s"),
)
BY_KEY = {f.key: f for f in FIELDS}


class SettingsError(ValueError):
    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))
        self.errors = errors


# --- odczyt / zapis wartości ----------------------------------------------------------------


def get_value(settings: Settings, key: str) -> Any:
    obj: Any = settings
    for part in key.split("."):
        obj = getattr(obj, part)
    return obj


def to_ui(field: Field, value: Any) -> Any:
    """Wartość z Settings -> JSON dla UI."""
    if field.kind == "secret":
        return None
    if field.kind == "paths":
        return [str(p) for p in value]
    if field.kind == "path":
        return str(value) if value is not None else None
    if field.scale != 1:
        return round(value / field.scale, 3)
    return value


# --- Docker: ścieżki z dysku komputera -> ścieżki w kontenerze -------------------------------
# docker-compose montuje PHOTOS_DIR jako /mnt/zdjecia i OUTPUT_DIR jako /mnt/wyniki i przekazuje
# obie zmienne do kontenera. Poza Dockerem tych zmiennych nie ma i ścieżki zostają bez zmian.
DOCKER_MOUNTS = (("PHOTOS_DIR", "/mnt/zdjecia"), ("OUTPUT_DIR", "/mnt/wyniki"))


def docker_mounts() -> list[tuple[str, str]]:
    """Pary (katalog na komputerze, katalog w kontenerze) – tylko gdy program działa w Dockerze."""
    result = []
    for env, mount in DOCKER_MOUNTS:
        host = (os.environ.get(env) or "").strip().rstrip("/")
        if host and Path(mount).is_dir():
            result.append((host, mount))
    return result


def to_container(text: str) -> str:
    """/home/ja/Zdjecia/Telefon -> /mnt/zdjecia/Telefon, gdy /home/ja/Zdjecia to PHOTOS_DIR."""
    clean = text.strip().rstrip("/") or text.strip()
    for host, mount in sorted(docker_mounts(), key=lambda m: -len(m[0])):
        if clean == host:
            return mount
        if clean.startswith(host + "/"):
            return mount + clean[len(host):]
    return text


def to_host(path: str) -> str:
    """Odwrotność to_container: /mnt/zdjecia/Telefon -> /home/ja/Zdjecia/Telefon (do wyświetlania)."""
    for host, mount in sorted(docker_mounts(), key=lambda m: -len(m[1])):
        try:
            rest = Path(path).relative_to(mount).as_posix()
        except ValueError:
            continue
        return host if rest == "." else f"{host}/{rest}"
    return path


def inside_mounts(path: Path) -> bool:
    """W Dockerze dozwolone są tylko zamontowane katalogi (reszta to wnętrze kontenera)."""
    mounts = docker_mounts()
    if not mounts:
        return True
    resolved = path.resolve()
    return any(resolved == Path(m) or Path(m) in resolved.parents for _, m in mounts)


def docker_hint(env: str) -> str:
    mounts = dict(docker_mounts())
    if not mounts:
        return ""
    mount = dict(DOCKER_MOUNTS)[env]
    host = os.environ.get(env, "")
    return (
        f". Program działa w Dockerze i widzi tylko {host} (w kontenerze {mount}) z podfolderami. "
        f"Inny katalog: zmień {env} w pliku .env i uruchom „docker compose up -d”."
    )


def parse(field: Field, raw: Any) -> Any:
    """Wartość z UI -> wartość dla Settings; ValueError z polskim komunikatem."""
    k = field.kind
    if k == "bool":
        if not isinstance(raw, bool):
            raise ValueError("Oczekiwano tak/nie")
        return raw
    if k in ("int", "float"):
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
            raise ValueError("Podaj liczbę")
        try:
            number = float(str(raw).replace(",", "."))
        except ValueError:
            raise ValueError("Podaj liczbę") from None
        if k == "int" and not number.is_integer():
            raise ValueError("Podaj liczbę całkowitą")
        if field.min is not None and number < field.min:
            raise ValueError(f"Najmniej {field.min:g}")
        if field.max is not None and number > field.max:
            raise ValueError(f"Najwięcej {field.max:g}")
        value = number * field.scale
        return int(round(value)) if k == "int" or field.scale != 1 else value
    if k == "paths":
        items = raw if isinstance(raw, list) else str(raw or "").splitlines()
        paths = []
        for item in items:
            item = str(item).strip()
            if not item:
                continue
            path = Path(to_container(item)).expanduser()
            if not path.is_absolute():
                raise ValueError(f"Ścieżka musi być pełna: {item}")
            if not path.is_dir() or not inside_mounts(path):
                raise ValueError(f"Katalog nie istnieje: {item}{docker_hint('PHOTOS_DIR')}")
            paths.append(path.resolve())
        return tuple(paths)
    if k == "path":
        text = str(raw or "").strip()
        if not text:
            if field.nullable:
                return None
            raise ValueError("Pole nie może być puste")
        path = Path(to_container(text)).expanduser()
        if not path.is_absolute():
            raise ValueError("Ścieżka musi być pełna, np. /home/ja/Zdjecia/PhotoAI")
        if not inside_mounts(path):
            raise ValueError(f"Ten folder jest poza katalogami udostępnionymi programowi{docker_hint('OUTPUT_DIR')}")
        return path.resolve()
    text = str(raw if raw is not None else "").strip()
    if k == "secret":
        return text
    if k == "timezone":
        from zoneinfo import ZoneInfo

        try:
            ZoneInfo(text)
        except Exception:
            raise ValueError("Nieznana strefa czasowa – wpisz np. Europe/Warsaw") from None
        return text
    if not text:
        raise ValueError("Pole nie może być puste")
    if k == "host":
        if "://" in text or "/" in text or " " in text:
            raise ValueError("Podaj sam adres, np. 192.168.1.50 – bez http:// i bez portu")
    if k == "text" and any(c in text for c in '/\\:*?"<>|'):
        raise ValueError("Nazwa folderu nie może zawierać / \\ : * ? \" < > |")
    if len(text) > 300:
        raise ValueError("Za długie")
    return text


def apply(base: Settings, values: dict[str, Any]) -> Settings:
    """Settings z podmienionymi wartościami (klucze z kropką trafiają do AIEndpoint)."""
    top: dict[str, Any] = {}
    nested: dict[str, dict[str, Any]] = {}
    for key, value in values.items():
        if "." in key:
            endpoint, attr = key.split(".", 1)
            nested.setdefault(endpoint, {})[attr] = value
        else:
            top[key] = value
    for endpoint, changes in nested.items():
        current: AIEndpoint = getattr(base, endpoint)
        top[endpoint] = dataclasses.replace(current, **changes)
    return dataclasses.replace(base, **top)


def check_writable(path: Path) -> Optional[str]:
    """Tworzy folder i sprawdza zapis; zwraca powód odrzucenia albo None."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".photoai-write-test"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as exc:
        return f"Brak prawa zapisu w {path}: {exc.strerror or exc}"
    return None


# --- baza -------------------------------------------------------------------------------------


def load_overrides(session: Session) -> dict[str, Any]:
    """Zapisane w bazie zmiany (tylko znane, poprawne klucze – stare/błędne są pomijane)."""
    result: dict[str, Any] = {}
    for row in session.scalars(select(SettingOverride)):
        field = BY_KEY.get(row.key)
        if field is None:
            continue
        try:
            result[row.key] = parse_stored(field, json.loads(row.value))
        except (ValueError, TypeError):
            continue
    return result


def parse_stored(field: Field, raw: Any) -> Any:
    """Wartość z bazy: jak z UI, ale bez sprawdzania istnienia katalogów (np. dysk chwilowo odłączony)."""
    k = field.kind
    if k == "paths":
        if not isinstance(raw, list):
            raise TypeError(raw)
        return tuple(Path(p) for p in raw)
    if k == "path":
        return Path(raw) if raw else None
    if k == "bool":
        if not isinstance(raw, bool):
            raise TypeError(raw)
        return raw
    if k == "int" or field.scale != 1:
        return int(raw)
    if k == "float":
        return float(raw)
    if not isinstance(raw, str):
        raise TypeError(raw)
    return raw


def to_stored(field: Field, value: Any) -> str:
    if field.kind == "paths":
        return json.dumps([str(p) for p in value])
    if field.kind == "path":
        return json.dumps(str(value) if value is not None else None)
    return json.dumps(value)


def save(session: Session, changes: dict[str, Any], reset: list[str]) -> None:
    for key in reset:
        session.execute(delete(SettingOverride).where(SettingOverride.key == key))
    for key, value in changes.items():
        session.merge(SettingOverride(key=key, value=to_stored(BY_KEY[key], value)))
    session.commit()


def effective(base: Settings, session: Session) -> Settings:
    return apply(base, load_overrides(session))


# --- opis dla UI ------------------------------------------------------------------------------


def source_of(field: Field, overridden: bool) -> str:
    if overridden:
        return "app"
    if any(os.environ.get(name) for name in field.env):
        return "env"
    return "default"


def describe(base: Settings, current: Settings, overrides: dict[str, Any]) -> list[dict[str, Any]]:
    defaults = Settings(data_dir=base.data_dir, database_url="")
    out = []
    for f in FIELDS:
        value = get_value(current, f.key)
        out.append(
            {
                "key": f.key,
                "label": f.label,
                "group": f.group,
                "kind": f.kind,
                "help": f.help,
                "min": f.min,
                "max": f.max,
                "unit": f.unit,
                "nullable": f.nullable,
                "env": f.env[0],
                "value": to_ui(f, value),
                "secret_set": bool(value) if f.kind == "secret" else None,
                "source": source_of(f, f.key in overrides),
                # wartość, do której wróci „Przywróć” (z .env albo domyślna)
                "fallback": to_ui(f, get_value(base, f.key)),
                "fallback_source": source_of(f, False),
                "default": to_ui(f, get_value(defaults, f.key)),
                "restarts": sorted(f.stages),
            }
        )
    return out
