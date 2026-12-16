"""Zakładka „Druk”: PDF z odbitkami ułożonymi na kartkach A4."""
from __future__ import annotations

import io
import re

from PIL import Image

from app.services.printing import DPI, PAPER_MM, layout_for

from .conftest import image_bytes, make_zip, smooth_image, wait_for_archives


def _import(client, tmp_path):
    z = make_zip(
        tmp_path / "druk.zip",
        {
            "poziome.jpg": image_bytes(smooth_image(1, (1200, 800))),
            "pionowe.jpg": image_bytes(smooth_image(2, (600, 900))),
            "zepsute.jpg": b"to nie jest obraz",
        },
    )
    ids = [a["id"] for a in client.post("/api/archives", json={"paths": [str(z)]}).json()["queued"]]
    wait_for_archives(client, ids)
    items = client.get("/api/photos", params={"limit": 50}).json()["items"]
    return {i["path_in_archive"]: i for i in items}


def _images(pdf: bytes) -> list[tuple[int, int]]:
    """Wymiary osadzonych obrazów JPEG."""
    sizes = []
    for m in re.finditer(rb"/Subtype /Image /Width \d+ /Height \d+ .*?/Length (\d+) >>\nstream\n", pdf):
        data = pdf[m.end() : m.end() + int(m.group(1))]
        sizes.append(Image.open(io.BytesIO(data)).size)
    return sizes


def test_layouts_fit_a4_with_margins():
    expected = {"10x15": 2, "9x13": 4, "13x18": 2}
    for fmt, per_page in expected.items():
        lay = layout_for(fmt)
        assert lay.per_page == per_page, fmt
        assert lay.origin_x >= 5 and lay.origin_y >= 5
        assert lay.origin_x * 2 + lay.cols * lay.cell_w == PAPER_MM[0]
        assert lay.origin_y * 2 + lay.rows * lay.cell_h == PAPER_MM[1]


def test_pdf_with_copies_rotation_and_errors(client, tmp_path):
    p = _import(client, tmp_path)
    # filtr po kilku statusach naraz (bez AI zdjęcia zostają NEW)
    assert client.get("/api/photos", params=[("status", "PHOTO"), ("status", "NEW")]).json()["total"] == 3
    assert client.get("/api/photos", params=[("status", "PHOTO"), ("status", "ANALYZED")]).json()["total"] == 0

    formats = {f["key"]: f for f in client.get("/api/print/formats").json()}
    assert formats["10x15"]["per_page"] == 2 and formats["9x13"]["per_page"] == 4

    body = {"items": [{"id": p["poziome.jpg"]["id"], "copies": 2}, {"id": p["pionowe.jpg"]["id"], "copies": 1}], "format": "10x15"}
    r = client.post("/api/print/pdf", json=body)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf"
    assert "odbitki-10x15-2-kartek.pdf" in r.headers["content-disposition"]
    pdf = r.content
    assert pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF")
    assert b"/Count 2" in pdf  # 3 odbitki po 2 na kartce
    assert pdf.count(b"/MediaBox [0 0 595.276 841.890]") == 2  # A4
    # każde zdjęcie zapisane raz, oba obrócone do poziomej komórki 15×10 cm w 300 dpi
    cell = (round(150 / 25.4 * DPI), round(100 / 25.4 * DPI))
    assert _images(pdf) == [cell, cell]
    assert b" l S" in pdf  # znaczniki cięcia

    no_marks = client.post("/api/print/pdf", json={**body, "cut_marks": False, "fit": "fit", "format": "9x13"})
    assert no_marks.status_code == 200 and b" l S" not in no_marks.content and b"/Count 1" in no_marks.content
    assert not list((client.app.state.settings.data_dir / "print").glob("*.pdf"))  # plik tymczasowy sprzątnięty

    broken = client.post("/api/print/pdf", json={"items": [{"id": p["zepsute.jpg"]["id"]}]})
    assert broken.status_code in (404, 422) and broken.json()["detail"]["missing"] == [p["zepsute.jpg"]["id"]]
    assert client.post("/api/print/pdf", json={"items": [{"id": 9999}]}).status_code == 404
    too_many = client.post("/api/print/pdf", json={"items": [{"id": p["poziome.jpg"]["id"], "copies": 50}] * 11})
    assert too_many.status_code == 422
