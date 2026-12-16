"""Strona Ustawienia: pierwszeństwo baza > .env > domyślne, zapis w bazie, walidacja,
restart tylko potrzebnych etapów i sprawdzanie połączenia z serwerami AI."""
from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

from sqlalchemy import select

from app.config import AIEndpoint

from .conftest import image_bytes, make_client, make_zip, wait_for_archives
from .fake_vlm import FakeVLMServer, free_port
from .test_ai_stages import tinted
from .test_face_server import StubModel, TOKEN as FACE_TOKEN, start_server


def fields(client) -> dict[str, dict]:
    return {f["key"]: f for f in client.get("/api/settings").json()["fields"]}


def stage(client, name: str) -> dict:
    return next(s for s in client.get("/api/pipeline").json()["stages"] if s["name"] == name)


def test_settings_listing(client, monkeypatch):
    data = client.get("/api/settings").json()
    assert {g["id"] for g in data["groups"]} == {"files", "triage", "analysis", "recheck", "videos", "faces", "network"}
    f = {x["key"]: x for x in data["fields"]}
    assert f["phash_threshold"]["value"] == 4 and f["phash_threshold"]["source"] == "default"
    assert f["max_archive_uncompressed_bytes"]["value"] == 100 and f["max_archive_uncompressed_bytes"]["unit"] == "GiB"
    assert f["triage.port"]["env"] == "PHOTOAI_TRIAGE_PORT"
    # sekretów nie wysyłamy do przeglądarki
    assert f["faces.api_key"]["value"] is None and f["faces.api_key"]["secret_set"] is False
    assert f["triage.api_key"]["value"] is None and f["triage.api_key"]["secret_set"] is True
    # baza, katalog danych i token – tylko w .env, hasło bazy zamaskowane
    env_only = {e["env"]: e for e in data["env_only"]}
    assert {"PHOTOAI_DATABASE_URL", "PHOTOAI_DATA_DIR", "PHOTOAI_API_TOKEN"} <= set(env_only)
    assert "photoai:photoai@" not in env_only["PHOTOAI_DATABASE_URL"]["value"]
    assert all(k not in f for k in ("database_url", "data_dir", "api_token"))

    monkeypatch.setenv("PHOTOAI_PHASH_THRESHOLD", "6")
    assert fields(client)["phash_threshold"]["source"] == "env"


def test_settings_saved_in_db_and_survive_restart(settings, tmp_path):
    out = tmp_path / "wyniki"
    with make_client(settings) as c:
        r = c.put(
            "/api/settings",
            json={"changes": {"phash_threshold": 8, "output_dir": str(out), "max_archive_uncompressed_bytes": "2,5",
                              "faces.api_key": "tajne", "face_cluster_eps": 0.42}},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert sorted(body["changed"]) == sorted(
            ["phash_threshold", "output_dir", "max_archive_uncompressed_bytes", "faces.api_key", "face_cluster_eps"]
        )
        assert body["restarted"] == ["analysis"]  # klucz serwera twarzy; reszta działa bez restartu
        assert out.is_dir()  # folder wyników założony przy zapisie
        f = {x["key"]: x for x in body["fields"]}
        assert f["phash_threshold"] == {**f["phash_threshold"], "value": 8, "source": "app", "fallback": 4, "fallback_source": "default"}
        assert f["max_archive_uncompressed_bytes"]["value"] == 2.5
        assert f["faces.api_key"]["secret_set"] is True and f["faces.api_key"]["value"] is None
        assert c.get("/api/pipeline").json()["output_dir"] == str(out.resolve())

    # Nowe uruchomienie z tym samym .env: wartości z bazy wygrywają.
    with make_client(settings) as c:
        current = c.app.state.settings
        assert current.phash_threshold == 8
        assert current.output_dir == out.resolve()
        assert current.max_archive_uncompressed_bytes == int(2.5 * 1024**3)
        assert current.faces.api_key == "tajne" and current.faces.host == settings.faces.host
        assert current.face_cluster_eps == 0.42
        assert c.app.state.pipeline.ingest.settings.phash_threshold == 8

        # „Przywróć” usuwa wpis z bazy – wraca wartość z .env/domyślna.
        r = c.put("/api/settings", json={"reset": ["phash_threshold", "output_dir"]}).json()
        f = {x["key"]: x for x in r["fields"]}
        assert f["phash_threshold"]["value"] == 4 and f["phash_threshold"]["source"] == "default"
        assert f["output_dir"]["value"] is None
        assert r["restarted"] == []
        assert c.app.state.settings.output_dir is None

    with make_client(settings) as c:
        assert c.app.state.settings.phash_threshold == 4
        assert c.app.state.settings.faces.api_key == "tajne"


def test_settings_validation(client, tmp_path):
    before = fields(client)
    r = client.put(
        "/api/settings",
        json={
            "changes": {
                "triage.port": 0,
                "triage.host": "http://192.168.1.5:1234",
                "analysis_threads": 2.5,
                "face_min_score": "dużo",
                "browse_roots": [str(tmp_path / "nie-ma")],
                "output_dir": "wzgledna/sciezka",
                "helper_dir_name": "a/b",
                "triage_enabled": "tak",
                "nie_istnieje": 1,
                "phash_threshold": 5,  # poprawne, ale nie zapisze się, bo reszta ma błędy
            }
        },
    )
    assert r.status_code == 422
    errors = r.json()["detail"]["errors"]
    assert set(errors) == {
        "triage.port", "triage.host", "analysis_threads", "face_min_score", "browse_roots",
        "output_dir", "helper_dir_name", "triage_enabled", "nie_istnieje",
    }
    assert errors["triage.port"] == "Najmniej 1"
    assert "bez http://" in errors["triage.host"]
    assert fields(client) == before

    # browse_roots: lista albo tekst z katalogami w osobnych wierszach
    other = tmp_path / "inne"
    other.mkdir()
    r = client.put("/api/settings", json={"changes": {"browse_roots": f"{tmp_path}\n\n{other}\n"}})
    assert r.status_code == 200, r.text
    assert fields(client)["browse_roots"]["value"] == [str(tmp_path.resolve()), str(other.resolve())]
    assert client.get("/api/browse", params={"path": str(other)}).status_code == 200


def test_enabling_triage_from_settings_restarts_only_triage(settings, tmp_path):
    """Odsiew wyłączony w .env, włączony w aplikacji: etap startuje bez restartu programu."""
    zip_path = make_zip(
        tmp_path / "tel.zip",
        {"a.jpg": image_bytes(tinted(1, "green")), "czat.png": image_bytes(tinted(2, "red"))},
    )
    with FakeVLMServer() as vlm:
        cfg = replace(settings, ai_retry_base_delay_s=0.05, triage=AIEndpoint("127.0.0.1", free_port(), "zly-model"))
        with make_client(cfg) as c:
            aid = c.post("/api/archives", json={"paths": [str(zip_path)]}).json()["queued"][0]["id"]
            wait_for_archives(c, [aid])
            assert stage(c, "triage")["enabled"] is False
            ingest_before = c.app.state.pipeline.ingest
            analysis_before = c.app.state.pipeline.analysis

            r = c.put(
                "/api/settings",
                json={"changes": {"triage_enabled": True, "triage.port": vlm.port, "triage.model": "fake-model"}},
            )
            assert r.status_code == 200, r.text
            assert r.json()["restarted"] == ["triage"]
            assert c.app.state.pipeline.ingest is ingest_before
            assert c.app.state.pipeline.analysis is analysis_before
            assert stage(c, "triage")["enabled"] is True
            deadline = time.monotonic() + 20
            while stage(c, "triage")["queue"] and time.monotonic() < deadline:
                time.sleep(0.05)
            statuses = sorted(p["status"] for p in c.get("/api/photos").json()["items"])
            assert statuses == ["PHOTO", "TRASH_CANDIDATE"]
            assert {r["model"] for r in vlm.state.requests} == {"fake-model"}


def test_connection_check_vlm(client):
    with FakeVLMServer() as vlm:
        ok = client.post("/api/settings/test", json={"target": "triage", "host": "127.0.0.1", "port": vlm.port,
                                                     "model": "qwen2.5-vl-3b-instruct"}).json()
        assert ok["ok"] is True and "qwen2.5-vl-7b-instruct" in ok["models"]
        missing = client.post("/api/settings/test", json={"target": "analysis", "host": "127.0.0.1", "port": vlm.port,
                                                          "model": "inny"}).json()
        assert missing["ok"] is False and "nie ma modelu" in missing["message"]
    dead = client.post("/api/settings/test", json={"target": "triage", "host": "127.0.0.1", "port": free_port(),
                                                   "model": "x"}).json()
    assert dead["ok"] is False and "Brak połączenia" in dead["message"]
    bad = client.post("/api/settings/test", json={"target": "triage", "host": "http://x", "port": 1})
    assert bad.status_code == 422


def test_connection_check_faces(client):
    with start_server(StubModel()) as server:
        body = {"target": "faces", "host": "127.0.0.1", "port": server.port}
        deadline = time.monotonic() + 5
        while (r := client.post("/api/settings/test", json={**body, "api_key": FACE_TOKEN}).json())["message"].startswith(
            "Serwer odpowiada, model"
        ) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert r["ok"] is True and "CPU" in r["message"] and r["providers"] == ["CPUExecutionProvider"]
        wrong = client.post("/api/settings/test", json={**body, "api_key": "zly"}).json()
        assert wrong["ok"] is False and "token" in wrong["message"]
        # bez api_key – używa zapisanego (tu pustego) tokenu
        saved = client.post("/api/settings/test", json=body).json()
        assert saved["ok"] is False


def _fake_docker(monkeypatch, tmp_path: Path, output_host: str) -> tuple[Path, Path]:
    """Udaje kontener: /host/media i /host/home z komputera oraz OUTPUT_DIR jako mnt_wyniki."""
    from app import docker_paths

    prefix, out = tmp_path / "host", tmp_path / "mnt_wyniki"
    (prefix / "media").mkdir(parents=True)
    (prefix / "home").mkdir()
    out.mkdir()
    monkeypatch.setattr(docker_paths, "HOST_PREFIX", str(prefix))
    monkeypatch.setattr(docker_paths, "OUTPUT_MOUNT", ("OUTPUT_DIR", str(out)))
    monkeypatch.setenv("OUTPUT_DIR", output_host)
    return prefix, out


def test_split_paths_accepts_commas_semicolons_and_lines():
    from app.docker_paths import split_paths

    assert split_paths('"/media/ja/NOSNIK USB/google driv", /home/ja/Pobrane ;/mnt/dysk\n\n /srv/x ,') == [
        "/media/ja/NOSNIK USB/google driv", "/home/ja/Pobrane", "/mnt/dysk", "/srv/x",
    ]
    assert split_paths("  ") == []


def test_docker_host_paths_are_mapped(client, tmp_path, monkeypatch):
    """W Dockerze ścieżka z komputera (/home/..., /media/...) zamienia się na ścieżkę w kontenerze."""
    prefix, out = _fake_docker(monkeypatch, tmp_path, "/home/ja/Wyniki/")
    (prefix / "home" / "ja" / "Zdjecia" / "Telefon").mkdir(parents=True)
    (prefix / "media" / "ja" / "USB").mkdir(parents=True)

    r = client.put("/api/settings", json={"changes": {
        "browse_roots": "/home/ja/Zdjecia/Telefon, /media/ja/USB",
        "output_dir": "/home/ja/Wyniki/2024",
    }})
    assert r.status_code == 200, r.text
    f = {x["key"]: x for x in r.json()["fields"]}
    assert f["browse_roots"]["value"] == [
        str((prefix / "home" / "ja" / "Zdjecia" / "Telefon").resolve()), str((prefix / "media" / "ja" / "USB").resolve()),
    ]
    assert f["output_dir"]["value"] == str((out / "2024").resolve())

    # katalog spoza montowania i folder wyników w katalogu tylko do odczytu – komunikat mówi, co zrobić
    r = client.put("/api/settings", json={"changes": {"browse_roots": str(tmp_path), "output_dir": "/media/ja/USB"}})
    errors = r.json()["detail"]["errors"]
    assert "PHOTOS_DIR" in errors["browse_roots"] and "po przecinku" in errors["browse_roots"]
    assert "docker compose up -d" in errors["browse_roots"]
    assert "OUTPUT_DIR" in errors["output_dir"]

    # zakładka 1 też przyjmuje ścieżkę z komputera
    opened = client.get("/api/browse", params={"path": "/home/ja/Zdjecia/Telefon"}).json()
    assert opened["path"] == str((prefix / "home" / "ja" / "Zdjecia" / "Telefon").resolve())
    assert opened["path_host"] == "/home/ja/Zdjecia/Telefon"


def test_photos_dir_list_from_env_becomes_browse_places(settings, tmp_path, monkeypatch):
    """PHOTOS_DIR="a, b" (w Dockerze trafia do PHOTOAI_BROWSE_ROOTS) – każdy katalog na liście miejsc."""
    from app.config import _paths

    prefix, out = _fake_docker(monkeypatch, tmp_path, "/media/ja/NOSNIK USB/PhotoAI")
    usb = prefix / "media" / "ja" / "NOSNIK USB"
    (usb / "google driv").mkdir(parents=True)
    (usb / "PhotoAI").mkdir()
    (prefix / "home" / "ja" / "Pobrane").mkdir(parents=True)
    make_zip(usb / "google driv" / "a.zip", {"x.jpg": image_bytes(tinted(1, "green"))})
    roots = _paths('"/media/ja/NOSNIK USB/google driv", /home/ja/Pobrane, /media/ja/NOSNIK USB')
    settings = replace(settings, browse_roots=roots, output_dir=out.resolve())
    assert roots == (
        (usb / "google driv").resolve(), (prefix / "home" / "ja" / "Pobrane").resolve(), usb.resolve(),
    )

    with make_client(settings) as c:
        places = c.get("/api/browse").json()["places"]
        assert [p["host_path"] for p in places] == [
            "/media/ja/NOSNIK USB/google driv", "/home/ja/Pobrane", "/media/ja/NOSNIK USB",
        ]
        assert [p["zips"] for p in places] == [1, 0, 0]
        # folder wyników widać pod /host/media, ale na liście podfolderów go nie ma
        opened = c.get("/api/browse", params={"path": "/media/ja/NOSNIK USB"}).json()
        assert [d["name"] for d in opened["dirs"]] == ["google driv"]
        # katalog spoza listy jest niedostępny, choć leży w zamontowanym /media
        (prefix / "media" / "ja" / "inne").mkdir()
        assert c.get("/api/browse", params={"path": "/media/ja/inne"}).status_code == 403


def test_legacy_docker_paths_are_migrated(client, tmp_path):
    """Archiwa z bazy starej wersji (/mnt/zdjecia/...) dostają ścieżki w nowych katalogach."""
    import json

    from app.models import Archive, ArchiveStatus, SettingOverride
    from app.services import legacy_paths

    root = tmp_path / "usb" / "google driv"
    (root / "2023").mkdir(parents=True)
    (root / "2023" / "a.zip").write_bytes(b"zip")
    factory = client.app.state.session_factory
    with factory() as session:
        session.add_all([
            Archive(path="/mnt/zdjecia/google driv/2023/a.zip", output_dir=str(tmp_path / "out"), label="a",
                    status=ArchiveStatus.DONE),
            Archive(path="/mnt/zdjecia/brak.zip", output_dir=str(tmp_path / "out"), label="b", status=ArchiveStatus.DONE),
            SettingOverride(key="browse_roots", value=json.dumps(["/mnt/zdjecia/google driv"])),
        ])
        session.commit()
        assert legacy_paths.migrate(session, (root,)) == 1
        paths = sorted(session.scalars(select(Archive.path)))
        assert paths == ["/mnt/zdjecia/brak.zip", str((root / "2023" / "a.zip").resolve())]
        assert session.get(SettingOverride, "browse_roots") is None
        assert legacy_paths.migrate(session, (root,)) == 0
