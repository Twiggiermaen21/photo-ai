"""Ścieżki z komputera <-> ścieżki w kontenerze Dockera oraz lista katalogów z .env.

docker-compose montuje z komputera całe /media, /home i /mnt (tylko do odczytu) pod /host/...
oraz OUTPUT_DIR jako /mnt/wyniki (do zapisu). Poza Dockerem tych katalogów nie ma i ścieżki
zostają bez zmian. Moduł nie importuje reszty aplikacji (używają go config i settings_registry).
"""
from __future__ import annotations

import os
import re
from pathlib import Path

HOST_PREFIX = "/host"
HOST_DIRS = ("/media", "/home", "/mnt")
OUTPUT_MOUNT = ("OUTPUT_DIR", "/mnt/wyniki")
# Do wersji z jednym PHOTOS_DIR katalog ze zdjęciami był montowany tutaj (patrz legacy_paths).
LEGACY_PHOTOS_MOUNT = "/mnt/zdjecia"

# Kilka katalogów: po przecinku, średniku albo w osobnych wierszach. Na Linuksie także „:”
# (dawny zapis PHOTOAI_BROWSE_ROOTS); na Windows nie, bo „C:” to część ścieżki.
_SEPARATORS = re.compile(r"[,;:\n\r]" if os.pathsep == ":" else r"[,;\n\r]")


def split_paths(value: str) -> list[str]:
    """'"/a b", /c ; /d' -> ['/a b', '/c', '/d'] (bez pustych i bez cudzysłowów)."""
    items = []
    for part in _SEPARATORS.split(value or ""):
        part = part.strip().strip("\"'").strip()
        if part:
            items.append(part)
    return items


def docker_mounts() -> list[tuple[str, str]]:
    """Pary (katalog na komputerze, katalog w kontenerze) – tylko gdy program działa w Dockerze."""
    result = []
    env, mount = OUTPUT_MOUNT
    host = (os.environ.get(env) or "").strip().rstrip("/")
    if host and Path(mount).is_dir():
        result.append((host, mount))
    for directory in HOST_DIRS:
        mount = HOST_PREFIX + directory
        if Path(mount).is_dir():
            result.append((directory, mount))
    return result


def to_container(text: str) -> str:
    """/media/ja/USB/Telefon -> /host/media/ja/USB/Telefon; OUTPUT_DIR/x -> /mnt/wyniki/x."""
    clean = text.strip().rstrip("/") or text.strip()
    for host, mount in sorted(docker_mounts(), key=lambda m: -len(m[0])):
        if clean == host:
            return mount
        if clean.startswith(host + "/"):
            return mount + clean[len(host):]
    return text


def to_host(path: str) -> str:
    """Odwrotność to_container (do wyświetlania)."""
    for host, mount in sorted(docker_mounts(), key=lambda m: -len(m[1])):
        try:
            rest = Path(path).relative_to(mount).as_posix()
        except ValueError:
            continue
        return host if rest == "." else f"{host}/{rest}"
    return path


def inside_mounts(path: Path, writable: bool = False) -> bool:
    """W Dockerze dozwolone są tylko zamontowane katalogi; do zapisu tylko OUTPUT_DIR."""
    mounts = docker_mounts()
    if not mounts:
        return True
    if writable:
        mounts = [m for m in mounts if m[1] == OUTPUT_MOUNT[1]]
    resolved = path.resolve()
    return any(resolved == Path(m) or Path(m) in resolved.parents for _, m in mounts)


def docker_hint(env: str) -> str:
    """Dopisek do komunikatu o błędnej ścieżce: co zmienić w .env (pusty poza Dockerem)."""
    if not docker_mounts():
        return ""
    if env == OUTPUT_MOUNT[0]:
        host = os.environ.get(env, "")
        return (
            f". Program działa w Dockerze i zapisuje tylko w {host} (w kontenerze {OUTPUT_MOUNT[1]}) z podfolderami. "
            f"Inny folder: zmień {env} w pliku .env i uruchom „docker compose up -d”."
        )
    return (
        f". Program działa w Dockerze i widzi tylko foldery z {', '.join(HOST_DIRS)} komputera. "
        f"Katalogi z ZIP-ami wpisz w {env} w pliku .env (kilka – po przecinku) i uruchom „docker compose up -d”."
    )
