"""Zakładka „Biblioteka”: przegląd dobrych zdjęć i usuwanie wybranych."""
from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import select

from app.models import Face, Person, Photo, PhotoStatus
from app.services.layout import sorted_root
from app.services.thumbnails import thumbnail_path

from .conftest import exif_with, image_bytes, make_zip, smooth_image, wait_for_archives


def test_library_lists_good_photos_and_deletes_everywhere(client, tmp_path, settings):
    a = image_bytes(smooth_image(31), exif=exif_with(date="2020:05:01 10:00:00"))
    b = image_bytes(smooth_image(32))
    z = make_zip(tmp_path / "album.zip", {"A.jpg": a, "B.jpg": b, "B_kopia.jpg": b, "C.jpg": image_bytes(smooth_image(33))})
    ids = [x["id"] for x in client.post("/api/archives", json={"paths": [str(z)]}).json()["queued"]]
    wait_for_archives(client, ids)

    factory = client.app.state.session_factory
    with factory() as s:
        by_name = {Path(p.path_in_archive).name: p for p in s.scalars(select(Photo))}
        for name in ("A.jpg", "B.jpg"):
            by_name[name].status = PhotoStatus.ANALYZED
        person = Person()
        s.add(person)
        s.flush()
        s.add(Face(photo_id=by_name["A.jpg"].id, person_id=person.id, x1=0, y1=0, x2=1, y2=1, det_score=0.9, embedding=bytes(2048)))
        s.commit()
        photo_id = {n: p.id for n, p in by_name.items()}
    assert by_name["B_kopia.jpg"].status == PhotoStatus.DUPLICATE

    assert client.post("/api/pipeline/organize").status_code == 200
    lib = client.get("/api/library").json()
    assert lib["total"] == 2 and {y["year"]: y["photos"] for y in lib["years"]} == {2020: 1, None: 1}
    listed = client.get("/api/photos", params=[("status", "PHOTO"), ("status", "KEPT"), ("status", "ANALYZED"), ("year", "2020")]).json()
    assert [p["id"] for p in listed["items"]] == [photo_id["A.jpg"]]
    assert client.get("/api/photos", params={"status": "ANALYZED", "undated": "true"}).json()["total"] == 1

    with factory() as s:
        photo_a = s.get(Photo, photo_id["A.jpg"])
        current, sorted_file = Path(photo_a.current_path), Path(photo_a.sorted_path)
        person_link = sorted_root(photo_a.archive, settings) / "Osoby" / "Osoba_1" / sorted_file.name
    person_link.parent.mkdir(parents=True)
    os.link(sorted_file, person_link)
    client.get(f"/api/photos/{photo_id['A.jpg']}/thumbnail")  # podgląd w pamięci podręcznej
    assert client.get("/api/persons").json()[0]["photos"] == 1

    # bez potwierdzenia nic się nie dzieje; zdjęć spoza biblioteki nie da się tu usunąć
    assert client.post("/api/library/delete", json={"ids": [photo_id["A.jpg"]]}).status_code == 422
    r = client.post("/api/library/delete", json={"ids": [photo_id["B_kopia.jpg"], photo_id["C.jpg"]], "confirm": True}).json()
    assert (r["changed"], r["skipped"]) == (0, 2)

    r = client.post("/api/library/delete", json={"ids": [photo_id["A.jpg"]], "confirm": True}).json()
    assert (r["changed"], r["skipped"], r["failed"], r["duplicates_left"]) == (1, 0, [], 0)
    assert not current.exists() and not sorted_file.exists() and not person_link.exists()
    sha = client.get(f"/api/photos/{photo_id['A.jpg']}").json()["sha256"]
    assert not any(thumbnail_path(settings.thumbnails_dir, sha, size).exists() for size in (320, 1280, 2048))
    with factory() as s:
        assert s.get(Photo, photo_id["A.jpg"]).status == PhotoStatus.DELETED
        assert s.scalar(select(Face).where(Face.photo_id == photo_id["A.jpg"])) is None
    assert client.get("/api/persons").json() == []  # osoba bez zdjęć znika z listy
    assert Path(z).is_file()  # oryginalny ZIP zostaje

    r = client.post("/api/library/delete", json={"ids": [photo_id["B.jpg"]], "confirm": True}).json()
    assert (r["changed"], r["duplicates_left"]) == (1, 1)  # kopia B czeka w poczekalni
    assert client.get("/api/library").json()["total"] == 0
