"""Sprzątanie na koniec: zostają tylko Posortowane/ i Filmy/Posortowane/."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from app.models import Photo, PhotoStatus, Video
from app.services.layout import relocate
from app.services.triage import TriageAnswer

from .conftest import exif_with, image_bytes, make_zip, smooth_image, wait_for_archives
from .test_videos import _wait_videos, mp4


def test_finish_keeps_only_sorted_and_everything_still_works(client, tmp_path, settings):
    b = image_bytes(smooth_image(42))
    z = make_zip(
        tmp_path / "telefon.zip",
        {
            "A.jpg": image_bytes(smooth_image(41), exif=exif_with(date="2021:06:01 12:00:00")),
            "B.jpg": b,
            "B_kopia.jpg": b,
            "C.jpg": image_bytes(smooth_image(43)),
            "VID_20210601_120000.mp4": mp4(datetime(2021, 6, 1, 10, 0)),
        },
    )
    ids = [x["id"] for x in client.post("/api/archives", json={"paths": [str(z)]}).json()["queued"]]
    wait_for_archives(client, ids)
    _wait_videos(client, archives=1)

    factory = client.app.state.session_factory
    with factory() as s:
        photos = {Path(p.path_in_archive).name: p for p in s.scalars(select(Photo))}
        photos["A.jpg"].status = photos["B.jpg"].status = PhotoStatus.ANALYZED
        photos["C.jpg"].status = PhotoStatus.PHOTO  # jeszcze nieprzeanalizowane – zostaje w Zdjecia/
        for name in ("A.jpg", "B.jpg", "C.jpg"):
            relocate(photos[name], photos[name].archive, settings)  # bez AI: z Oczekujace/ do Zdjecia/
        s.commit()
        pid = {n: p.id for n, p in photos.items()}
        working = {n: Path(p.current_path) for n, p in photos.items()}
    client.post("/api/pipeline/organize")
    client.get(f"/api/photos/{pid['A.jpg']}/thumbnail")

    plan = client.get("/api/finish").json()
    assert plan["busy"] is None
    assert (plan["photos_ready"], plan["photos_unsorted"], plan["videos_ready"], plan["review_waiting"]) == (2, 1, 1, 1)
    assert plan["photos_ready_frees"] == 0  # dowiązania twarde: to te same pliki co w Posortowane/
    assert plan["thumbnails_files"] >= 1
    folders = {f["name"]: f["files"] for f in plan["folders"]}
    assert folders["Zdjecia"] == 3 and folders["Filmy/Wszystkie"] == 1 and folders["Powtorzenia"] == 1

    assert client.post("/api/finish", json={"photos": True}).status_code == 422  # bez potwierdzenia
    r = client.post("/api/finish", json={"photos": True, "videos": True, "thumbnails": True, "confirm": True}).json()
    assert (r["photos"], r["videos"], r["failed"]) == (2, 1, [])
    assert r["thumbnails"] >= 1

    assert not working["A.jpg"].exists() and not working["B.jpg"].exists()
    assert working["C.jpg"].exists() and working["B_kopia.jpg"].exists()  # nieposortowane i poczekalnia bez zmian
    with factory() as s:
        a = s.get(Photo, pid["A.jpg"])
        assert a.current_path == a.sorted_path and Path(a.sorted_path).is_file()
        video = s.scalar(select(Video))
        assert video.current_path == video.sorted_path and Path(video.sorted_path).is_file()
    assert not (working["A.jpg"].parents[1] / "Filmy" / "Wszystkie").exists()  # pusty folder usunięty

    after = client.get("/api/finish").json()
    assert (after["photos_ready"], after["videos_ready"], after["thumbnails_files"]) == (0, 0, 0)
    assert client.get(f"/api/photos/{pid['A.jpg']}/thumbnail").status_code == 200  # podgląd z Posortowane/
    assert client.post("/api/pipeline/organize").json()["sorted_new"] == 0

    # drugi przegląd uzna B za śmieć: jedyna kopia jedzie do Kosz/, nie znika
    with factory() as s:
        s.get(Photo, pid["B.jpg"]).recheck_state = "PENDING"
        s.commit()
    flagged = client.app.state.pipeline.recheck._flag(pid["B.jpg"], TriageAnswer(category="DOCUMENT_NOTE", confidence=0.9, reason="kartka"))
    assert flagged
    with factory() as s:
        b_photo = s.get(Photo, pid["B.jpg"])
        assert b_photo.status == PhotoStatus.TRASH_CANDIDATE and b_photo.sorted_path is None
        assert "Kosz" in Path(b_photo.current_path).parts and Path(b_photo.current_path).is_file()

    # usunięcie z biblioteki po sprzątaniu kasuje plik w Posortowane/
    sorted_a = Path(client.get(f"/api/photos/{pid['A.jpg']}").json()["sorted_path"])
    assert client.post("/api/library/delete", json={"ids": [pid["A.jpg"]], "confirm": True}).json()["changed"] == 1
    assert not sorted_a.exists()
