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


def test_import_dirs_listing_and_restriction(settings, tmp_path):
    imports = tmp_path / "imports"
    (imports / "2019").mkdir(parents=True)
    inside = make_zip(imports / "2019" / "wakacje.ZIP", {"a.jpg": image_bytes(smooth_image(1))})
    (imports / "notatka.txt").write_text("x")
    outside = make_zip(tmp_path / "outside.zip", {"a.jpg": b"1"})

    with make_client(replace(settings, import_dirs=(imports.resolve(),))) as c:
        listing = c.get("/api/imports").json()
        assert [i["name"] for i in listing["items"]] == ["2019/wakacje.ZIP"]
        assert listing["items"][0]["archive_id"] is None

        body = c.post("/api/archives", json={"paths": [str(outside), str(tmp_path / "nie-ma.zip")]}).json()
        assert body["queued"] == []
        assert all("poza katalogami importu" in r["reason"] for r in body["rejected"])

        _import_all(c, inside)
        item = c.get("/api/imports").json()["items"][0]
        assert item["archive_status"] == "DONE"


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
