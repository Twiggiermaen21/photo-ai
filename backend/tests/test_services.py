from __future__ import annotations

import random
import zipfile
from datetime import datetime

import numpy as np
import pytest

from app.services.dedup import DuplicateIndex
from app.services.extractor import ArchiveError, extract_images, safe_relative_path
from app.services.imaging import analyze_file, phash_distance

from .conftest import exif_with, image_bytes, make_zip, smooth_image


def test_analyze_reads_exif_date_gps_and_camera(tmp_path):
    path = tmp_path / "a.jpg"
    path.write_bytes(
        image_bytes(
            smooth_image(1),
            exif=exif_with(date="2021:07:15 14:30:00", gps=(52.2297, -21.0122), make="TestCam"),
        )
    )
    info = analyze_file(path)
    assert info.error is None
    assert info.taken_at == datetime(2021, 7, 15, 14, 30)
    assert info.gps_latitude == pytest.approx(52.2297, abs=1e-4)
    assert info.gps_longitude == pytest.approx(-21.0122, abs=1e-4)
    assert info.gps_altitude == pytest.approx(120.5)
    assert info.camera_make == "TestCam"
    assert (info.width, info.height) == (640, 480)
    assert len(info.sha256) == 64 and len(info.phash) == 16


def test_analyze_corrupt_image_keeps_sha_and_reports_error(tmp_path):
    path = tmp_path / "broken.jpg"
    path.write_bytes(b"\xff\xd8\xff\xe0 to nie jest jpeg")
    info = analyze_file(path)
    assert info.sha256 and info.phash is None and info.error


def test_rotated_copy_has_same_phash(tmp_path):
    """Obrót przez tag Orientation vs. fizycznie obrócone piksele -> ten sam pHash."""
    img = smooth_image(2)
    a, b = tmp_path / "a.png", tmp_path / "b.jpg"
    a.write_bytes(image_bytes(img.rotate(-90, expand=True), "PNG"))
    exif = exif_with()
    exif[0x0112] = 6  # obróć o 90° w prawo przy wyświetlaniu
    b.write_bytes(image_bytes(img, exif=exif, quality=95))
    ia, ib = analyze_file(a), analyze_file(b)
    assert (ib.width, ib.height) == (480, 640)
    assert phash_distance(ia.phash, ib.phash) <= 4


def test_multi_frame_heic_uses_primary_frame(tmp_path):
    """HEIC z kilkoma obrazami (seria / Live Photo): liczy się klatka główna, nie pierwsza."""
    primary, other = smooth_image(3), smooth_image(4, (320, 240))
    heic = tmp_path / "burst.heic"
    other.save(heic, save_all=True, append_images=[primary], primary_index=1, quality=90)
    ref = tmp_path / "primary.png"
    ref.write_bytes(image_bytes(primary, "PNG"))

    info = analyze_file(heic)
    assert info.error is None
    assert (info.width, info.height) == (640, 480)
    assert phash_distance(info.phash, analyze_file(ref).phash) <= 4


@pytest.mark.parametrize(
    "name, expected",
    [("../../evil.jpg", "evil.jpg"), ("C:/Windows/x.jpg", "Windows/x.jpg"), ('a/b:c?.jpg', "a/b_c_.jpg")],
)
def test_safe_relative_path(name, expected):
    assert safe_relative_path(name).as_posix() == expected


def test_extract_only_images_and_block_zip_slip(tmp_path):
    zp = make_zip(
        tmp_path / "x.zip",
        {
            "../../escape.jpg": b"1",
            "album/p.png": b"2",
            "notes.txt": b"3",
            "__MACOSX/album/._p.png": b"4",
            "video.mp4": b"5",
        },
    )
    dest = tmp_path / "out"
    result = extract_images(zp, dest, 10**9)
    names = sorted(f.path.relative_to(dest).as_posix() for f in result.files)
    assert names == ["album/p.png", "escape.jpg"]
    assert result.skipped == 3
    assert result.skipped_extensions == {".mp4": 1, ".txt": 1, "<systemowe/ukryte>": 1}
    assert not (tmp_path / "escape.jpg").exists()


def test_extract_rejects_oversized_archive(tmp_path):
    zp = make_zip(tmp_path / "x.zip", {"a.jpg": b"0" * 1000})
    with pytest.raises(ArchiveError):
        extract_images(zp, tmp_path / "out", 100)


def test_extract_bad_zip(tmp_path):
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"nope")
    with pytest.raises(ArchiveError):
        extract_images(bad, tmp_path / "out", 100)
    assert not zipfile.is_zipfile(bad)


def test_index_near_search_matches_brute_force():
    rng = random.Random(0)
    index = DuplicateIndex(threshold=4)
    hashes = {}
    for pid in range(1, 2001):
        h = rng.getrandbits(64)
        hashes[pid] = h
        index.add(pid, f"sha{pid}", f"{h:016x}")
    for _ in range(300):
        base = hashes[rng.randrange(1, 2001)]
        flips = rng.sample(range(64), rng.randrange(0, 7))
        q = base
        for bit in flips:
            q ^= 1 << bit
        brute = min(((bin(q ^ h).count("1"), pid) for pid, h in hashes.items()))
        found = index.find_near(f"{q:016x}")
        if brute[0] <= 4:
            assert found is not None and (found.distance, found.photo_id) == brute
        else:
            assert found is None


# --- grupowanie twarzy: DBSCAN o stałej pamięci ------------------------------------------


def _faces_like(seed: int, people: int, n: int, spread: float, dominant: int = 0):
    rng = np.random.default_rng(seed)
    centers = rng.normal(size=(people, 512))
    centers /= np.linalg.norm(centers, axis=1, keepdims=True)
    who = np.concatenate([np.zeros(dominant, int), rng.integers(0, people, n - dominant)])
    x = centers[who] + rng.normal(scale=spread, size=(n, 512))
    # trochę "szumu": pojedyncze obce twarze
    x[: n // 20] = rng.normal(size=(n // 20, 512))
    return (x / np.linalg.norm(x, axis=1, keepdims=True)).astype(np.float32)


def _same_partition(a, b) -> bool:
    """Te same grupy (numeracja może się różnić) i ten sam szum."""
    if not np.array_equal(a == -1, b == -1):
        return False
    pairs = {(int(x), int(y)) for x, y in zip(a, b) if x != -1}
    return len({x for x, _ in pairs}) == len(pairs) == len({y for _, y in pairs})


@pytest.mark.parametrize("min_samples", [2, 3, 5])
@pytest.mark.parametrize("spread", [0.02, 0.035])  # 0.035: klastry "stykają się" – sprawdza łączenie łańcuchowe
def test_dbscan_cosine_matches_sklearn(min_samples, spread):
    from sklearn.cluster import DBSCAN

    from app.services.faces import dbscan_cosine

    x = _faces_like(1, people=40, n=1500, spread=spread, dominant=400)
    ref = DBSCAN(eps=0.5, min_samples=min_samples, metric="cosine", algorithm="brute").fit_predict(x)
    # mały budżet -> wiele porcji: sprawdza łączenie klastrów między porcjami
    got = dbscan_cosine(x, eps=0.5, min_samples=min_samples, budget_bytes=200_000)
    if min_samples <= 2:
        assert _same_partition(ref, got)
    else:
        # punkty brzegowe przy dwóch klastrach mogą trafić do dowolnego z nich – porównujemy rdzenie
        assert np.array_equal(ref == -1, got == -1)
        sims = x @ x.T >= 0.5
        core = sims.sum(axis=1) >= min_samples
        assert _same_partition(np.where(core, ref, -1), np.where(core, got, -1))
    assert got.max() + 1 == len(set(got) - {-1})  # etykiety 0..k-1


def test_dbscan_cosine_edge_cases():
    from app.services.faces import dbscan_cosine

    assert dbscan_cosine(np.empty((0, 512), np.float32), 0.5, 2).shape == (0,)
    one = _faces_like(2, people=1, n=40, spread=0.01)[:1]
    assert dbscan_cosine(one, 0.5, 2).tolist() == [-1]
    assert dbscan_cosine(one, 0.5, 1).tolist() == [0]  # min_samples=1: każdy punkt to klaster
