"""Strona Ustawienia: pierwszeństwo baza > .env > domyślne, zapis w bazie, walidacja,
restart tylko potrzebnych etapów i sprawdzanie połączenia z serwerami AI."""
from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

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


def test_docker_host_paths_are_mapped(client, tmp_path, monkeypatch):
    """W Dockerze ścieżka z komputera (PHOTOS_DIR/...) zamienia się na ścieżkę w kontenerze."""
    from app import settings_registry as reg

    mount_photos, mount_out = tmp_path / "mnt_zdjecia", tmp_path / "mnt_wyniki"
    (mount_photos / "Telefon").mkdir(parents=True)
    mount_out.mkdir()
    monkeypatch.setattr(reg, "DOCKER_MOUNTS", (("PHOTOS_DIR", str(mount_photos)), ("OUTPUT_DIR", str(mount_out))))
    monkeypatch.setenv("PHOTOS_DIR", "/home/ja/Zdjecia")
    monkeypatch.setenv("OUTPUT_DIR", "/home/ja/Wyniki/")

    r = client.put("/api/settings", json={"changes": {
        "browse_roots": "/home/ja/Zdjecia/Telefon",
        "output_dir": "/home/ja/Wyniki/2024",
    }})
    assert r.status_code == 200, r.text
    f = {x["key"]: x for x in r.json()["fields"]}
    assert f["browse_roots"]["value"] == [str((mount_photos / "Telefon").resolve())]
    assert f["output_dir"]["value"] == str((mount_out / "2024").resolve())

    # katalog spoza montowania – komunikat mówi, co zrobić
    r = client.put("/api/settings", json={"changes": {"browse_roots": str(tmp_path), "output_dir": str(tmp_path)}})
    errors = r.json()["detail"]["errors"]
    assert "PHOTOS_DIR" in errors["browse_roots"] and "docker compose up -d" in errors["browse_roots"]
    assert "OUTPUT_DIR" in errors["output_dir"]

    # zakładka 1 też przyjmuje ścieżkę z komputera
    assert client.get("/api/browse", params={"path": "/home/ja/Zdjecia/Telefon"}).json()["path"] == str((mount_photos / "Telefon").resolve())


def test_browse_lists_places_with_host_paths(client, tmp_path, monkeypatch):
    from app import settings_registry as reg

    mount = tmp_path / "mnt_zdjecia"
    (mount / "google driv").mkdir(parents=True)
    make_zip(mount / "google driv" / "a.zip", {"x.jpg": image_bytes(tinted(1, "green"))})
    monkeypatch.setattr(reg, "DOCKER_MOUNTS", (("PHOTOS_DIR", str(mount)), ("OUTPUT_DIR", str(tmp_path / "brak"))))
    monkeypatch.setenv("PHOTOS_DIR", "/media/ja/NOSNIK USB")
    # katalog spoza montowania jest odrzucany przy zapisie
    assert client.put("/api/settings", json={"changes": {"browse_roots": f"/media/ja/NOSNIK USB/google driv\n{tmp_path}"}}).status_code == 422
    assert client.put("/api/settings", json={"changes": {"browse_roots": "/media/ja/NOSNIK USB/google driv"}}).status_code == 200

    places = client.get("/api/browse").json()["places"]
    assert places[0] == {"path": str((mount / "google driv").resolve()), "host_path": "/media/ja/NOSNIK USB/google driv",
                         "available": True, "zips": 1}
    assert len(places) == 1
    opened = client.get("/api/browse", params={"path": places[0]["path"]}).json()
    assert opened["path_host"] == "/media/ja/NOSNIK USB/google driv"
