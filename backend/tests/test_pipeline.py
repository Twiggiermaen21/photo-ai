"""Test end-to-end: API -> worker -> baza/pliki."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import Archive, DuplicateKind, Photo, PhotoStatus

from .conftest import exif_with, image_bytes, make_client, make_zip, smooth_image, wait_for_archives


def _photos_by_name(client: TestClient) -> dict[str, dict]:
    items = client.get("/api/photos", params={"limit": 1000}).json()["items"]
    return {Path(p["path_in_archive"]).name: p for p in items}


def _build_archives(tmp_path: Path) -> tuple[Path, Path]:
    a = image_bytes(smooth_image(10), exif=exif_with(date="2020:05:01 10:00:00"), quality=90)
    b = image_bytes(smooth_image(20), "PNG")
    zip1 = make_zip(
        tmp_path / "2020.zip",
        {
            "album/A.jpg": a,
            "album/A_copy.jpg": a,                                                     # dokładny duplikat
            "album/A_small.jpg": image_bytes(smooth_image(10).resize((320, 240)), quality=75),  # wizualny, gorszy
            "album/B.png": b,
            "album/notes.txt": b"nie zdjecie",
            "album/broken.jpg": b"\xff\xd8\xff uszkodzony",
        },
    )
    zip2 = make_zip(
        tmp_path / "2021.zip",
        {
            "A_big.jpg": image_bytes(smooth_image(10, (1280, 960)), quality=92),  # lepsza wersja A
            "B_copy.png": b,
        },
    )
    return zip1, zip2


def test_full_pipeline(client: TestClient, tmp_path: Path, settings):
    zip1, zip2 = _build_archives(tmp_path)

    # --- archiwum 1 ----------------------------------------------------------
    r = client.post("/api/archives", json={"paths": [str(zip1)]})
    assert r.status_code == 202, r.text
    a1 = r.json()["queued"][0]["id"]
    (arch1,) = wait_for_archives(client, [a1])
    assert arch1["status"] == "DONE"
    assert (arch1["files_total"], arch1["files_processed"], arch1["files_skipped"]) == (5, 5, 1)
    assert arch1["photos_by_status"]["NEW"] == 3 and arch1["photos_by_status"]["DUPLICATE"] == 2
    assert arch1["skipped_extensions"] == {".txt": 1}

    p = _photos_by_name(client)
    assert p["A.jpg"]["status"] == "NEW"
    assert p["A.jpg"]["taken_at"] == "2020-05-01T10:00:00"
    assert p["A_copy.jpg"]["status"] == "DUPLICATE"
    assert p["A_copy.jpg"]["duplicate_kind"] == "EXACT"
    assert p["A_copy.jpg"]["duplicate_of_id"] == p["A.jpg"]["id"]
    assert p["A_small.jpg"]["duplicate_kind"] == "NEAR"
    assert p["A_small.jpg"]["duplicate_of_id"] == p["A.jpg"]["id"]
    assert p["A_small.jpg"]["phash_distance"] <= 4
    assert p["B.png"]["status"] == "NEW"
    assert p["broken.jpg"]["status"] == "NEW" and p["broken.jpg"]["error"]

    # Folder pomocniczy obok ZIP-a: każdy plik w podfolderze zgodnym ze statusem
    helper = tmp_path.resolve() / "PhotoAI"
    assert arch1["output_dir"] == str(helper) and arch1["label"] == "2020"
    assert Path(p["A_copy.jpg"]["current_path"]) == helper / "Powtorzenia" / "2020" / "album" / "A_copy.jpg"
    assert Path(p["A_copy.jpg"]["current_path"]).is_file()
    assert not Path(p["A_copy.jpg"]["extracted_path"]).exists()
    assert Path(p["A.jpg"]["current_path"]) == helper / "Oczekujace" / "2020" / "album" / "A.jpg"
    assert Path(p["broken.jpg"]["current_path"]) == helper / "Nieczytelne" / "2020" / "album" / "broken.jpg"
    dup_root = helper / "Powtorzenia"

    # --- archiwum 2: lepsza wersja A przejmuje rolę oryginału ----------------
    a2 = client.post("/api/archives", json={"paths": [str(zip2)]}).json()["queued"][0]["id"]
    wait_for_archives(client, [a2])
    p = _photos_by_name(client)
    big = p["A_big.jpg"]
    assert big["status"] == "NEW"
    assert p["A.jpg"]["status"] == "DUPLICATE" and p["A.jpg"]["duplicate_of_id"] == big["id"]
    assert dup_root in Path(p["A.jpg"]["current_path"]).parents
    for name in ("A_copy.jpg", "A_small.jpg"):
        assert p[name]["duplicate_of_id"] == big["id"]
        assert p[name]["duplicate_kind"] == "NEAR"
    assert p["B_copy.png"]["duplicate_kind"] == "EXACT" and p["B_copy.png"]["duplicate_of_id"] == p["B.png"]["id"]

    detail = client.get(f"/api/photos/{big['id']}").json()
    assert {Path(d["path_in_archive"]).name for d in detail["duplicates"]} == {"A.jpg", "A_copy.jpg", "A_small.jpg"}

    stats = client.get("/api/stats").json()
    assert stats["photos_total"] == 7
    assert stats["photos_by_status"]["NEW"] == 3  # A_big, B, broken
    assert stats["photos_by_status"]["DUPLICATE"] == 4
    assert stats["duplicates_by_kind"] == {"EXACT": 1, "NEAR": 3}
    assert stats["archives_by_status"]["DONE"] == 2
    assert stats["skipped_extensions"] == {".txt": 1}
    pipeline = client.get("/api/pipeline").json()
    assert {s["name"]: s["running"] for s in pipeline["stages"]}["ingest"] is True

    filtered = client.get("/api/photos", params={"status": "DUPLICATE", "archive_id": a1}).json()
    assert filtered["total"] == 3

    # --- reset archiwum 2 przywraca A jako oryginał --------------------------
    worker = client.app.state.pipeline.ingest
    with client.app.state.session_factory() as s:
        worker._reset_archive(s, s.get(Archive, a2))
        photos = {Path(x.path_in_archive).name: x for x in s.scalars(select(Photo))}
    assert set(photos) == {"A.jpg", "A_copy.jpg", "A_small.jpg", "B.png", "broken.jpg"}
    assert photos["A.jpg"].status == PhotoStatus.NEW
    assert Path(photos["A.jpg"].current_path) == Path(photos["A.jpg"].extracted_path)
    assert Path(photos["A.jpg"].current_path).is_file()
    assert photos["A_copy.jpg"].duplicate_of_id == photos["A.jpg"].id
    assert photos["A_copy.jpg"].duplicate_kind == DuplicateKind.EXACT
    assert photos["A_small.jpg"].duplicate_of_id == photos["A.jpg"].id


def test_index_survives_restart(settings, tmp_path: Path):
    zip1, _ = _build_archives(tmp_path)
    with make_client(settings) as c:
        wait_for_archives(c, [c.post("/api/archives", json={"paths": [str(zip1)]}).json()["queued"][0]["id"]])

    again = make_zip(tmp_path / "again.zip", {"B_again.png": image_bytes(smooth_image(20), "PNG")})
    with make_client(settings) as c:
        wait_for_archives(c, [c.post("/api/archives", json={"paths": [str(again)]}).json()["queued"][0]["id"]])
        p = _photos_by_name(c)
        assert p["B_again.png"]["duplicate_kind"] == "EXACT"
        assert p["B_again.png"]["duplicate_of_id"] == p["B.png"]["id"]


def test_enqueue_validation(client: TestClient, tmp_path: Path):
    zip1, _ = _build_archives(tmp_path)
    not_zip = tmp_path / "x.zip"
    not_zip.write_text("nope")
    r = client.post(
        "/api/archives",
        json={"paths": [str(zip1), str(zip1), str(tmp_path / "missing.zip"), str(not_zip), "relative.zip"]},
    )
    body = r.json()
    assert len(body["queued"]) == 1
    reasons = [x["reason"] for x in body["rejected"]]
    assert len(reasons) == 4
    assert any("już zarejestrowane" in x for x in reasons)
    assert any("nie istnieje" in x for x in reasons)
    assert any("ZIP" in x for x in reasons)
    assert any("absolutna" in x for x in reasons)

    assert client.post("/api/archives", json={"paths": []}).status_code == 422
    assert client.get("/api/archives/999").status_code == 404
    assert client.get("/api/photos/999").status_code == 404


def test_failed_archive_and_retry(settings, tmp_path: Path):
    from dataclasses import replace

    tiny = replace(settings, max_archive_uncompressed_bytes=10)
    zip1, _ = _build_archives(tmp_path)
    with make_client(tiny) as c:
        aid = c.post("/api/archives", json={"paths": [str(zip1)]}).json()["queued"][0]["id"]
        (a,) = wait_for_archives(c, [aid])
        assert a["status"] == "FAILED" and "limit" in a["error"]
        assert c.get("/api/archives", params={"status": "FAILED"}).json()[0]["id"] == aid

    with make_client(settings) as c:
        assert c.post(f"/api/archives/{aid}/retry").status_code == 202
        (a,) = wait_for_archives(c, [aid])
        assert a["status"] == "DONE" and a["error"] is None
        assert c.post(f"/api/archives/{aid}/retry").status_code == 409
