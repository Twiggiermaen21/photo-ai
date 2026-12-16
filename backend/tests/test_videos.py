"""Zakładka „Filmy”: filmy z ZIP-ów do jednego folderu, potem wg daty i miejsca – bez AI."""
from __future__ import annotations

import json
import os
import struct
import time
from datetime import datetime
from pathlib import Path

from app.models import Video
from app.services import videos as videos_service
from app.services.video_meta import date_from_name, read_video_meta, takeout_sidecar

from .conftest import image_bytes, make_zip, smooth_image, wait_for_archives


def box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def mp4(created_utc: datetime, gps: str | None = None, rotated: bool = False, apple_date: str | None = None) -> bytes:
    """Minimalny plik MP4: ftyp, mdat (przed moov, jak w nagraniach z telefonu), moov z mvhd/trak/udta."""
    seconds = int((created_utc - datetime(1904, 1, 1)).total_seconds())
    mvhd = box(b"mvhd", struct.pack(">IIIII", 0, seconds, seconds, 1000, 12500) + bytes(80))
    matrix = (0, 0x10000, 0, -0x10000, 0, 0, 0, 0, 0x40000000) if rotated else (0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
    tkhd = box(b"tkhd", bytes(4) + bytes(20) + bytes(8) + bytes(8) + struct.pack(">9i", *matrix) + struct.pack(">II", 1920 << 16, 1080 << 16))
    udta = b""
    if gps:
        text = gps.encode()
        udta += box(b"\xa9xyz", struct.pack(">HH", len(text), 0x15C7) + text)
    if apple_date:
        key = b"com.apple.quicktime.creationdate"
        keys = box(b"keys", bytes(4) + struct.pack(">I", 1) + struct.pack(">I4s", 8 + len(key), b"mdta") + key)
        ilst = box(b"ilst", box(struct.pack(">I", 1), box(b"data", struct.pack(">II", 1, 0) + apple_date.encode())))
        hdlr = box(b"hdlr", bytes(8) + b"mdta" + bytes(13))
        udta += box(b"meta", hdlr + keys + ilst)  # meta QuickTime: bez wersji
    moov = box(b"moov", mvhd + box(b"trak", tkhd) + (box(b"udta", udta) if udta else b""))
    return box(b"ftyp", b"isom" + bytes(4) + b"isommp41") + box(b"mdat", os.urandom(4096)) + moov


def _wait_videos(client, archives: int, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        s = client.get("/api/videos/summary").json()
        if s["archives_done"] == archives and s["archives_waiting"] == 0:
            return s
        time.sleep(0.1)
    raise AssertionError(f"Filmy nie zostały przeszukane: {s}")


def test_video_metadata_parsing(tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(mp4(datetime(2019, 7, 12, 12, 33), gps="+50.0614+019.9366+210.000/", rotated=True))
    meta = read_video_meta(clip, "DCIM/clip.mp4", "Europe/Warsaw")
    assert (meta.taken_at, meta.date_source) == (datetime(2019, 7, 12, 14, 33), "metadata")  # UTC -> czas polski
    assert (meta.latitude, meta.longitude) == (50.0614, 19.9366)
    assert (meta.width, meta.height, meta.duration_s) == (1080, 1920, 12.5)  # pionowy film z telefonu

    iphone = tmp_path / "IMG_0001.mov"
    iphone.write_bytes(mp4(datetime(2021, 1, 1), apple_date="2021-08-03T21:05:09+0200"))
    assert read_video_meta(iphone, "IMG_0001.mov", "Europe/Warsaw").taken_at == datetime(2021, 8, 3, 21, 5, 9)

    # nazwa z godziną wygrywa z mvhd (to bywa data przetworzenia), sama data – dopiero po mvhd
    assert date_from_name("PXL_20190712_143300123.mp4") == (datetime(2019, 7, 12, 14, 33), True)
    assert date_from_name("VID-20200105-WA0001.mp4") == (datetime(2020, 1, 5), False)
    assert date_from_name("film.avi") == (None, False)
    assert date_from_name("99990101_000000.mp4") == (None, False)

    names = ["T/old.mov.supplemental-metadata.json", "T/inny.mp4.json", "T/bardzo_dluga_nazwa_filmu_z_wakacji_nad_.json"]
    assert takeout_sidecar("T/old.mov", names) == names[0]
    assert takeout_sidecar("T/inny.mp4", names) == names[1]
    assert takeout_sidecar("T/bardzo_dluga_nazwa_filmu_z_wakacji_nad_morzem_2019.mp4", names) == names[2]
    assert takeout_sidecar("T/brak.mp4", names) is None


def test_videos_extracted_sorted_and_deduplicated(client, tmp_path, settings):
    clip = mp4(datetime(2019, 7, 12, 12, 33), gps="+50.0614+019.9366/")
    # 2018-08-01 10:00 UTC, Gdańsk
    sidecar = {"photoTakenTime": {"timestamp": "1533117600"}, "geoData": {"latitude": 54.352, "longitude": 18.6466}}
    zip1 = make_zip(
        tmp_path / "telefon.zip",
        {
            "DCIM/zdjecie.jpg": image_bytes(smooth_image(1)),
            "DCIM/Camera/clip.mp4": clip,
            "WhatsApp/VID-20200105-WA0001.mp4": os.urandom(2048),
            "Takeout/Google Photos/old.mov": os.urandom(3000),
            "Takeout/Google Photos/old.mov.supplemental-metadata.json": json.dumps(sidecar).encode(),
            "inne/film.avi": os.urandom(1000),
            "__MACOSX/DCIM/Camera/._clip.mp4": b"x",
        },
    )
    zip2 = make_zip(tmp_path / "kopia.zip", {"kopia/ten_sam_film.mp4": clip, "a.jpg": image_bytes(smooth_image(2))})
    ids = [a["id"] for a in client.post("/api/archives", json={"paths": [str(zip1), str(zip2)]}).json()["queued"]]
    wait_for_archives(client, ids)
    s = _wait_videos(client, archives=2)

    assert (s["videos"], s["duplicates"], s["with_date"], s["with_place"], s["without_date"]) == (4, 1, 3, 2, 1)
    assert s["errors"] == [] and s["moved"] == 0 and len(s["folders"]) == 1

    items = {v["name"]: v for v in client.get("/api/videos", params={"limit": 50}).json()["items"]}
    assert set(items) == {"clip.mp4", "VID-20200105-WA0001.mp4", "old.mov", "film.avi"}
    assert items["clip.mp4"]["folder"] == "Posortowane/2019/07/krakow"
    assert items["clip.mp4"]["taken_at"].startswith("2019-07-12T14:33") and items["clip.mp4"]["date_source"] == "metadata"
    assert items["old.mov"]["folder"] == "Posortowane/2018/08/gdansk" and items["old.mov"]["date_source"] == "google"
    assert items["VID-20200105-WA0001.mp4"]["folder"] == "Posortowane/2020/01"
    assert items["film.avi"]["folder"] == "Posortowane/Bez_daty"

    # każdy film raz w Filmy/Wszystkie i dowiązaniem w Posortowane
    sorted_clip = Path(items["clip.mp4"]["sorted_path"])
    all_dir = sorted_clip.parents[3].parent / "Wszystkie"
    assert sorted(p.name for p in all_dir.iterdir()) == ["VID-20200105-WA0001.mp4", "clip.mp4", "film.avi", "old.mov"]
    assert sorted_clip.read_bytes() == clip and os.stat(sorted_clip).st_nlink == 2
    assert not list(all_dir.parent.rglob("*.part")) and not list(all_dir.parent.rglob("._clip.mp4"))

    dups = client.get("/api/videos", params={"filter": "duplicates"}).json()["items"]
    assert [(d["name"], d["duplicate_of_name"], d["folder"]) for d in dups] == [("ten_sam_film.mp4", "clip.mp4", None)]
    assert [v["name"] for v in client.get("/api/videos", params={"filter": "no_date"}).json()["items"]] == ["film.avi"]

    # ponowne przeszukanie niczego nie dubluje
    assert client.post("/api/videos/rescan").json() == {"queued": 2}
    s2 = _wait_videos(client, archives=2)
    assert (s2["videos"], s2["duplicates"]) == (4, 1)
    assert len(list(all_dir.iterdir())) == 4
    stage = next(x for x in client.get("/api/pipeline").json()["stages"] if x["name"] == "videos")
    assert stage["queue"] == 0


def test_no_hardlinks_moves_instead_of_copying(tmp_path, monkeypatch):
    source = tmp_path / "Filmy" / "Wszystkie" / "a.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"film")
    video = Video(current_path=str(source), taken_at=datetime(2022, 5, 1))

    def no_links(*_a, **_k):
        raise PermissionError("exFAT")

    monkeypatch.setattr(videos_service.os, "link", no_links)
    assert videos_service.place_sorted(video, tmp_path / "Filmy") is False
    assert not source.exists()
    assert video.current_path == video.sorted_path == str(tmp_path / "Filmy" / "Posortowane" / "2022" / "05" / "a.mp4")
    assert Path(video.sorted_path).read_bytes() == b"film"
