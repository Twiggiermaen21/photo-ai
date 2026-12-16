"""Druk odbitek na zwykłej drukarce: zdjęcia ułożone na kartkach A4 w PDF z dokładnymi wymiarami.

PDF ma wymiary w milimetrach, więc wydrukowany w skali 100% daje odbitki dokładnie 10×15 cm itd.
Zdjęcia stykają się krawędziami (jedno cięcie rozdziela dwa sąsiednie), a znaczniki cięcia leżą
na marginesach. Każde zdjęcie jest w pliku raz – kolejne kopie tylko się do niego odwołują – a obrazy
są dekodowane i zapisywane po kolei, więc pamięć nie rośnie z liczbą zdjęć.
"""
from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Iterable, Literal

from PIL import Image, ImageOps

from . import imaging  # noqa: F401  – rejestruje obsługę HEIC

PAPER_MM = (210.0, 297.0)  # A4, pionowo
SAFE_MARGIN_MM = 5.0  # zwykłe drukarki nie drukują przy samej krawędzi kartki
DPI = 300
MM_TO_PT = 72 / 25.4

# nazwa → (dłuższy bok, krótszy bok) w mm
FORMATS: dict[str, tuple[float, float]] = {
    "10x15": (150.0, 100.0),
    "9x13": (130.0, 90.0),
    "13x18": (180.0, 130.0),
}
FORMAT_LABELS = {"10x15": "10 × 15 cm", "9x13": "9 × 13 cm", "13x18": "13 × 18 cm"}

Fit = Literal["fill", "fit"]


class PrintError(Exception):
    """Nie da się przygotować jednego ze zdjęć (plik uszkodzony albo w nieobsługiwanym formacie)."""

    def __init__(self, photo_id: int, reason: str):
        super().__init__(reason)
        self.photo_id = photo_id


@dataclass(frozen=True)
class Layout:
    format: str
    cell_w: float  # mm
    cell_h: float
    cols: int
    rows: int
    origin_x: float  # lewy górny róg siatki, mm od lewego górnego rogu kartki
    origin_y: float

    @property
    def per_page(self) -> int:
        return self.cols * self.rows

    def cell(self, index: int) -> tuple[float, float]:
        """Lewy górny róg komórki (mm), komórki numerowane wierszami."""
        row, col = divmod(index, self.cols)
        return self.origin_x + col * self.cell_w, self.origin_y + row * self.cell_h


def layout_for(fmt: str) -> Layout:
    """Najwięcej odbitek na kartce; przy remisie poziome komórki (większość zdjęć jest pozioma)."""
    long, short = FORMATS[fmt]
    area_w, area_h = PAPER_MM[0] - 2 * SAFE_MARGIN_MM, PAPER_MM[1] - 2 * SAFE_MARGIN_MM
    best: tuple[int, float, float, int, int] | None = None
    for w, h in ((long, short), (short, long)):
        cols, rows = int(area_w // w), int(area_h // h)
        if cols * rows and (best is None or cols * rows > best[0]):
            best = (cols * rows, w, h, cols, rows)
    assert best is not None, fmt
    _, w, h, cols, rows = best
    return Layout(
        format=fmt,
        cell_w=w,
        cell_h=h,
        cols=cols,
        rows=rows,
        origin_x=(PAPER_MM[0] - cols * w) / 2,
        origin_y=(PAPER_MM[1] - rows * h) / 2,
    )


def render_cell(source: Path, cell_w_mm: float, cell_h_mm: float, fit: Fit) -> tuple[bytes, int, int]:
    """Zdjęcie przygotowane do komórki: obrócone do jej orientacji, przycięte albo z białym marginesem."""
    w = round(cell_w_mm / 25.4 * DPI)
    h = round(cell_h_mm / 25.4 * DPI)
    with Image.open(source) as img:
        img.draft("RGB", (w, h))
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            background = Image.new("RGB", img.size, (255, 255, 255))
            background.paste(img, mask=img.getchannel("A"))
            img = background
        elif img.mode != "RGB":
            img = img.convert("RGB")
        if (img.width >= img.height) != (w >= h) and img.width != img.height:
            img = img.rotate(90, expand=True)
        if fit == "fill":
            img = ImageOps.fit(img, (w, h), Image.LANCZOS)
        else:
            img = ImageOps.pad(img, (w, h), Image.LANCZOS, color=(255, 255, 255))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=92, dpi=(DPI, DPI))
    return buf.getvalue(), w, h


def paginate(photo_ids: Iterable[int], per_page: int) -> list[list[int]]:
    ids = list(photo_ids)
    return [ids[i : i + per_page] for i in range(0, len(ids), per_page)]


def _pt(mm: float) -> str:
    return f"{mm * MM_TO_PT:.3f}"


def _cut_marks(layout: Layout) -> str:
    """Krótkie szare kreski na marginesach w miejscach cięć (krawędzie siatki i granice między zdjęciami)."""
    page_w, page_h = PAPER_MM
    gap, length = 1.5, 7.0
    xs = [layout.origin_x + c * layout.cell_w for c in range(layout.cols + 1)]
    ys = [layout.origin_y + r * layout.cell_h for r in range(layout.rows + 1)]
    top, bottom = ys[0], ys[-1]
    left, right = xs[0], xs[-1]
    lines = []
    for x in xs:
        lines.append((x, max(0.0, top - gap - length), x, top - gap))
        lines.append((x, bottom + gap, x, min(page_h, bottom + gap + length)))
    for y in ys:
        lines.append((max(0.0, left - gap - length), y, left - gap, y))
        lines.append((right + gap, y, min(page_w, right + gap + length), y))
    ops = ["q 0.45 G 0.4 w"]
    for x1, y1, x2, y2 in lines:
        ops.append(f"{_pt(x1)} {_pt(page_h - y1)} m {_pt(x2)} {_pt(page_h - y2)} l S")
    ops.append("Q")
    return "\n".join(ops)


class _PdfWriter:
    def __init__(self, out: BinaryIO):
        self.out = out
        self.offsets: dict[int, int] = {}
        self.pos = 0
        self._write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")

    def _write(self, data: bytes) -> None:
        self.out.write(data)
        self.pos += len(data)

    def obj(self, num: int, body: bytes, stream: bytes | None = None) -> None:
        self.offsets[num] = self.pos
        self._write(f"{num} 0 obj\n".encode() + body)
        if stream is not None:
            self._write(b"\nstream\n" + stream + b"\nendstream")
        self._write(b"\nendobj\n")

    def finish(self, root: int) -> None:
        size = max(self.offsets) + 1
        xref = self.pos
        rows = [b"0000000000 65535 f \n"] + [f"{self.offsets[n]:010d} 00000 n \n".encode() for n in range(1, size)]
        self._write(f"xref\n0 {size}\n".encode() + b"".join(rows))
        self._write(f"trailer\n<< /Size {size} /Root {root} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())


def write_pdf(out: BinaryIO, pages: list[list[int]], sources: dict[int, Path], layout: Layout, fit: Fit, cut_marks: bool) -> None:
    """`pages` – identyfikatory zdjęć na kolejnych kartkach (kopie się powtarzają), `sources` – ich pliki."""
    unique = list(dict.fromkeys(pid for page in pages for pid in page))
    image_obj = {pid: 3 + i for i, pid in enumerate(unique)}
    first_page = 3 + len(unique)
    page_objs = [first_page + 2 * i for i in range(len(pages))]
    page_w, page_h = PAPER_MM

    pdf = _PdfWriter(out)
    pdf.obj(1, b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{n} 0 R" for n in page_objs)
    pdf.obj(2, f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())

    for pid in unique:
        try:
            data, w, h = render_cell(sources[pid], layout.cell_w, layout.cell_h, fit)
        except Exception as exc:  # noqa: BLE001 – Pillow zgłasza różne wyjątki dla złych plików
            raise PrintError(pid, str(exc)) from exc
        header = (
            f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace /DeviceRGB "
            f"/BitsPerComponent 8 /Filter /DCTDecode /Length {len(data)} >>"
        )
        pdf.obj(image_obj[pid], header.encode(), data)

    for page, num in zip(pages, page_objs):
        ops = []
        for i, pid in enumerate(page):
            x, y = layout.cell(i)
            ops.append(
                f"q {_pt(layout.cell_w)} 0 0 {_pt(layout.cell_h)} {_pt(x)} {_pt(page_h - y - layout.cell_h)} cm /Im{pid} Do Q"
            )
        if cut_marks:
            ops.append(_cut_marks(layout))
        content = "\n".join(ops).encode()
        images = " ".join(f"/Im{pid} {image_obj[pid]} 0 R" for pid in dict.fromkeys(page))
        pdf.obj(
            num,
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_pt(page_w)} {_pt(page_h)}] "
                f"/Resources << /XObject << {images} >> >> /Contents {num + 1} 0 R >>"
            ).encode(),
        )
        pdf.obj(num + 1, f"<< /Length {len(content)} >>".encode(), content)
    pdf.finish(root=1)
