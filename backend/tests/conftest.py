from __future__ import annotations

import os
import random
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from PIL.TiffImagePlugin import IFDRational

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.config import Settings
from app.main import create_app

# Testy domyślnie działają na PostgreSQL (jak aplikacja) w osobnej bazie *_test.
# PHOTOAI_TEST_DATABASE_URL=sqlite -> szybki SQLite w katalogu tymczasowym testu.
TEST_DATABASE_URL = os.environ.get(
    "PHOTOAI_TEST_DATABASE_URL", "postgresql+psycopg://photoai:photoai@127.0.0.1:5433/photoai_test"
)


def smooth_image(seed: int, size: tuple[int, int] = (640, 480)) -> Image.Image:
    """Gładki, losowy obraz – stabilny pHash, różny dla różnych ziaren."""
    rng = random.Random(seed)
    small = Image.new("RGB", (6, 6))
    small.putdata([tuple(rng.randrange(256) for _ in range(3)) for _ in range(36)])
    return small.resize(size, Image.BICUBIC)


def exif_with(date: str | None = None, gps: tuple[float, float] | None = None, make: str | None = None) -> Image.Exif:
    exif = Image.Exif()
    if make:
        exif[0x010F] = make
        exif[0x0110] = "Model X"
    if date:
        exif.get_ifd(0x8769)[0x9003] = date
    if gps:
        lat, lon = gps
        g = exif.get_ifd(0x8825)

        def dms(v: float):
            v = abs(v)
            d = int(v)
            m = int((v - d) * 60)
            s = round((v - d - m / 60) * 3600, 2)
            return (IFDRational(d, 1), IFDRational(m, 1), IFDRational(int(s * 100), 100))

        g[1], g[2] = ("N" if lat >= 0 else "S"), dms(lat)
        g[3], g[4] = ("E" if lon >= 0 else "W"), dms(lon)
        g[5], g[6] = b"\x00", IFDRational(1205, 10)
    return exif


def image_bytes(img: Image.Image, fmt: str = "JPEG", **kwargs) -> bytes:
    import io

    buf = io.BytesIO()
    img.save(buf, fmt, **kwargs)
    return buf.getvalue()


def make_zip(path: Path, entries: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return path


def _fresh_postgres(url_text: str) -> str:
    """Zakłada bazę testową (jeśli trzeba) i czyści jej schemat przed testem."""
    url = make_url(url_text)
    if not (url.database or "").endswith("_test"):
        raise RuntimeError(f"Odmawiam czyszczenia bazy {url.database!r} – nazwa bazy testowej musi kończyć się na _test")
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            exists = conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database})
            if not exists:
                conn.exec_driver_sql(f'CREATE DATABASE "{url.database}"')
    except Exception as exc:
        pytest.exit(
            f"Brak połączenia z PostgreSQL ({url.render_as_string(hide_password=True)}): {exc}\n"
            "Uruchom bazę: docker compose up -d db  albo ustaw PHOTOAI_TEST_DATABASE_URL=sqlite",
            returncode=2,
        )
    finally:
        admin.dispose()
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    engine.dispose()
    return url_text


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    data = tmp_path / "data"
    if TEST_DATABASE_URL == "sqlite":
        database_url = f"sqlite:///{(data / 'test.db').as_posix()}"
        data.mkdir(parents=True, exist_ok=True)
    else:
        database_url = _fresh_postgres(TEST_DATABASE_URL)
    return Settings(
        data_dir=data,
        database_url=database_url,
        phash_threshold=4,
        analysis_threads=2,
        api_token=TEST_TOKEN,
        browse_roots=(tmp_path.resolve(),),
        # Etapy AI włączają tylko testy, które podstawiają fałszywy serwer VLM.
        triage_enabled=False,
        analysis_enabled=False,
        faces_enabled=False,
    )


TEST_TOKEN = "test-token"


def make_client(settings: Settings, token: str | None = TEST_TOKEN, **pipeline_overrides) -> TestClient:
    headers = {"X-API-Token": token} if token else {}
    return TestClient(create_app(settings, **pipeline_overrides), headers=headers)


@pytest.fixture
def client(settings: Settings):
    with make_client(settings) as c:
        yield c


def wait_for_archives(client: TestClient, ids: list[int], timeout: float = 30.0) -> list[dict]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items = [client.get(f"/api/archives/{i}").json() for i in ids]
        if all(a["status"] in ("DONE", "FAILED") for a in items):
            return items
        time.sleep(0.05)
    raise AssertionError(f"Archiwa nie skończyły się w {timeout}s: {items}")
