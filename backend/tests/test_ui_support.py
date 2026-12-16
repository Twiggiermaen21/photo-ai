"""Endpointy dla UI: miniatury, grupy duplikatów, katalogi importu, serwowanie frontendu."""
from __future__ import annotations

import io
from dataclasses import replace
from pathlib import Path

from PIL import Image

from .conftest import image_bytes, make_client, make_zip, smooth_image, wait_for_archives
from .test_pipeline import _build_archives, _photos_by_name


def _import_all(client, *zips: Path) -> None:
    ids = [a["id"] for a in client.post("/api/archives", json={"paths": [str(z) for z in zips]}).json()["queued"]]
    wait_for_archives(client, ids)


def test_thumbnail_is_jpeg_cached_by_sha(client, tmp_path, settings):
    zip1, _ = _build_archives(tmp_path)
    _import_all(client, zip1)
    p = _photos_by_name(client)

    r = client.get(f"/api/photos/{p['A.jpg']['id']}/thumbnail", params={"size": 320})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert max(Image.open(io.BytesIO(r.content)).size) == 320
    assert list(settings.thumbnails_dir.rglob(f"{p['A.jpg']['sha256']}.jpg"))

    # duży podgląd do przeglądarki pełnoekranowej: nie powiększa ponad oryginał
    big = client.get(f"/api/photos/{p['A.jpg']['id']}/thumbnail", params={"size": 2048})
    assert big.status_code == 200
    assert max(Image.open(io.BytesIO(big.content)).size) == min(2048, max(p["A.jpg"]["width"], p["A.jpg"]["height"]))

    # duplikat leży w duplicates/ – podgląd nadal działa
    assert client.get(f"/api/photos/{p['A_copy.jpg']['id']}/thumbnail").status_code == 200
    assert client.get(f"/api/photos/{p['broken.jpg']['id']}/thumbnail").status_code == 422
    assert client.get(f"/api/photos/{p['A.jpg']['id']}/thumbnail", params={"size": 999}).status_code == 422
    assert client.get("/api/photos/999/thumbnail").status_code == 404


def test_duplicate_groups(client, tmp_path):
    zip1, zip2 = _build_archives(tmp_path)
    _import_all(client, zip1, zip2)
    page = client.get("/api/duplicate-groups").json()
    assert page["total"] == 2
    biggest, smaller = page["items"]
    assert Path(biggest["original"]["path_in_archive"]).name == "A_big.jpg"
    assert {Path(d["path_in_archive"]).name for d in biggest["duplicates"]} == {"A.jpg", "A_copy.jpg", "A_small.jpg"}
    assert Path(smaller["original"]["path_in_archive"]).name == "B.png"

    exact = client.get("/api/duplicate-groups", params={"kind": "EXACT"}).json()
    assert exact["total"] == 1 and len(exact["items"][0]["duplicates"]) == 1  # B_copy


def test_photos_sorted_by_exif_date(client, tmp_path):
    zip1, _ = _build_archives(tmp_path)
    _import_all(client, zip1)
    items = client.get("/api/photos", params={"sort": "taken"}).json()["items"]
    assert Path(items[0]["path_in_archive"]).name == "A.jpg"  # jedyne z datą EXIF -> pierwsze


def test_browse_select_and_queue(settings, tmp_path):
    photos = tmp_path / "zdjecia"
    (photos / "2019").mkdir(parents=True)
    w1 = make_zip(photos / "2019" / "wakacje.ZIP", {"a.jpg": image_bytes(smooth_image(1))})
    make_zip(photos / "2019" / "telefon.zip", {"b.jpg": image_bytes(smooth_image(2))})
    (photos / "2019" / "notatka.txt").write_text("x")
    outside = tmp_path.parent / f"{tmp_path.name}_poza.zip"
    make_zip(outside, {"a.jpg": b"1"})

    with make_client(replace(settings, browse_roots=(photos.resolve(),))) as c:
        top = c.get("/api/browse").json()
        assert top["path"] is None and top["dirs"][0]["path"] == str(photos.resolve())

        root = c.get("/api/browse", params={"path": str(photos)}).json()
        assert [d["name"] for d in root["dirs"]] == ["2019"] and root["zips"] == []
        assert root["parent"] is None  # wyżej niż katalog startowy nie wolno
        assert [z["name"] for z in c.get("/api/browse", params={"path": str(photos), "recursive": True}).json()["zips"]] == [
            "2019/telefon.zip",
            "2019/wakacje.ZIP",
        ]

        folder = c.get("/api/browse", params={"path": str(photos / "2019")}).json()
        assert [z["name"] for z in folder["zips"]] == ["telefon.zip", "wakacje.ZIP"]
        assert folder["helper_dir"] == str((photos / "2019" / "PhotoAI").resolve())

        assert c.get("/api/browse", params={"path": str(tmp_path)}).status_code == 403
        body = c.post("/api/archives", json={"paths": [str(outside)]}).json()
        assert "poza dozwolonymi" in body["rejected"][0]["reason"]

        # kolejka: zaznaczone ZIP-y, przetwarzane po kolei; czekające można wyjąć z kolejki
        c.post("/api/pipeline/pause")
        queued = c.post("/api/archives", json={"paths": [z["path"] for z in folder["zips"]]}).json()["queued"]
        assert [q["label"] for q in queued] == ["telefon", "wakacje"]
        assert all(q["output_dir"] == folder["helper_dir"] for q in queued)
        assert c.delete(f"/api/archives/{queued[0]['id']}").status_code == 204
        c.post("/api/pipeline/resume")
        wait_for_archives(c, [queued[1]["id"]])
        assert c.delete(f"/api/archives/{queued[1]['id']}").status_code == 409

        item = next(z for z in c.get("/api/browse", params={"path": str(photos / "2019")}).json()["zips"] if z["name"] == "wakacje.ZIP")
        assert item["archive_status"] == "DONE" and item["path"] == str(w1.resolve())
        assert (photos / "2019" / "PhotoAI" / "Oczekujace" / "wakacje" / "a.jpg").is_file()


def test_frontend_served_with_csp(settings, tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>UI</title>", encoding="utf-8")
    with make_client(replace(settings, frontend_dir=dist), token=None) as c:
        r = c.get("/")
        assert r.status_code == 200 and "<title>UI</title>" in r.text
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert c.get("/api/stats").status_code == 401  # API ma pierwszeństwo przed plikami UI
        assert "content-security-policy" not in c.get("/api/health").headers


def test_output_dir_from_env_setting(settings, tmp_path):
    """PHOTOAI_OUTPUT_DIR: wszystkie ZIP-y rozpakowywane do jednego wskazanego folderu."""
    photos = tmp_path / "zdjecia"
    photos.mkdir()
    zip_path = make_zip(photos / "album.zip", {"a.jpg": image_bytes(smooth_image(1))})
    target = tmp_path.parent / f"{tmp_path.name}_wyniki"  # poza katalogami przeglądania – ustawił go admin

    with make_client(replace(settings, browse_roots=(photos.resolve(),), output_dir=target.resolve())) as c:
        listing = c.get("/api/browse", params={"path": str(photos)}).json()
        assert listing["helper_dir"] == str(target.resolve())
        assert c.get("/api/pipeline").json()["output_dir"] == str(target.resolve())
        queued = c.post("/api/archives", json={"paths": [str(zip_path)]}).json()["queued"]
        assert queued[0]["output_dir"] == str(target.resolve())
        wait_for_archives(c, [queued[0]["id"]])
    assert (target / "Oczekujace" / "album" / "a.jpg").is_file()
    assert not (photos / "PhotoAI").exists()


def test_load_dotenv(tmp_path, monkeypatch):
    from app.config import load_dotenv

    env = tmp_path / ".env"
    env.write_text(
        "# komentarz\n"
        "PHOTOAI_T_A=/mnt/zdjecia/wyniki\n"
        "export PHOTOAI_T_B = 'z spacją # nie komentarz'\n"
        "PHOTOAI_T_C=1234 # komentarz\n"
        "PHOTOAI_T_D=z_pliku\n",
        encoding="utf-8",
    )
    for key in ("PHOTOAI_T_A", "PHOTOAI_T_B", "PHOTOAI_T_C"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("PHOTOAI_T_D", "ze_srodowiska")
    load_dotenv(env, tmp_path / "brak.env")
    import os

    assert os.environ["PHOTOAI_T_A"] == "/mnt/zdjecia/wyniki"
    assert os.environ["PHOTOAI_T_B"] == "z spacją # nie komentarz"
    assert os.environ["PHOTOAI_T_C"] == "1234"
    assert os.environ["PHOTOAI_T_D"] == "ze_srodowiska"  # zmienne środowiska mają pierwszeństwo
    for key in ("PHOTOAI_T_A", "PHOTOAI_T_B", "PHOTOAI_T_C"):
        monkeypatch.delenv(key)
