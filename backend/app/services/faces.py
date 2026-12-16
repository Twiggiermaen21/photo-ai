"""Etap 3: wykrywanie twarzy (insightface/buffalo_l) i grupowanie osób (DBSCAN)."""
from __future__ import annotations

import logging
import threading
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageOps
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from ..models import Face, Person
from . import imaging  # noqa: F401  – rejestruje obsługę HEIC

log = logging.getLogger(__name__)

EMBEDDING_DIM = 512
DETECTION_MAX_SIDE = 1600  # większe zdjęcia zmniejszamy – szybciej, a twarze nadal wykrywalne


@dataclass(frozen=True)
class DetectedFace:
    x1: float  # współrzędne względne 0..1
    y1: float
    x2: float
    y2: float
    det_score: float
    embedding: np.ndarray  # float32[512], L2-znormalizowany


class FaceEngine:
    """Leniwie ładowany insightface. Brak biblioteki/modelu wyłącza twarze, nie cały etap."""

    def __init__(self, model_name: str, models_root: Path, min_score: float, min_size_px: int):
        self.model_name = model_name
        self.models_root = models_root
        self.min_score = min_score
        self.min_size_px = min_size_px
        self._app = None
        self._lock = threading.Lock()  # sesje ONNX używamy z jednego wątku naraz
        self.unavailable_reason: Optional[str] = None

    @property
    def available(self) -> bool:
        return self.unavailable_reason is None

    def _load(self):
        if self._app is None and self.unavailable_reason is None:
            try:
                from insightface.app import FaceAnalysis

                log.info("Ładuję model twarzy %s (pierwsze uruchomienie pobiera ~300 MB)", self.model_name)
                app = FaceAnalysis(
                    name=self.model_name,
                    root=str(self.models_root),
                    allowed_modules=["detection", "recognition"],
                )
                app.prepare(ctx_id=0, det_size=(640, 640))
                self._app = app
            except Exception as exc:
                self.unavailable_reason = f"{type(exc).__name__}: {exc}"[:300]
                log.warning("Rozpoznawanie twarzy wyłączone: %s", self.unavailable_reason)
        return self._app

    def detect(self, path: Path) -> list[DetectedFace]:
        with Image.open(path) as img:
            img.draft("RGB", (DETECTION_MAX_SIDE, DETECTION_MAX_SIDE))
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((DETECTION_MAX_SIDE, DETECTION_MAX_SIDE), Image.LANCZOS)
            bgr = np.asarray(img)[:, :, ::-1].copy()
        height, width = bgr.shape[:2]
        with self._lock:
            app = self._load()
            if app is None:
                return []
            raw = app.get(bgr)
        faces: list[DetectedFace] = []
        for f in raw:
            x1, y1, x2, y2 = (float(v) for v in f.bbox)
            if float(f.det_score) < self.min_score or min(x2 - x1, y2 - y1) < self.min_size_px:
                continue
            emb = getattr(f, "normed_embedding", None)
            if emb is None:
                continue
            faces.append(
                DetectedFace(
                    x1=max(0.0, x1 / width),
                    y1=max(0.0, y1 / height),
                    x2=min(1.0, x2 / width),
                    y2=min(1.0, y2 / height),
                    det_score=float(f.det_score),
                    embedding=np.asarray(emb, dtype=np.float32),
                )
            )
        return faces


def to_blob(embedding: np.ndarray) -> bytes:
    return np.asarray(embedding, dtype=np.float32).tobytes()


def from_blob(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)


@dataclass(frozen=True)
class ClusterResult:
    faces: int
    persons: int
    unassigned: int


def cluster_faces(session: Session, eps: float, min_samples: int) -> ClusterResult:
    """Grupuje wszystkie twarze w osoby (DBSCAN, metryka kosinusowa).

    Numery osób są stabilne: nowy klaster przejmuje ID osoby, do której należała
    większość jego twarzy w poprzednim przebiegu. Twarze "szum" (-1) nie mają osoby.
    """
    from sklearn.cluster import DBSCAN

    rows = session.execute(select(Face.id, Face.person_id, Face.embedding).order_by(Face.id)).all()
    if not rows:
        session.execute(delete(Person))
        session.commit()
        return ClusterResult(0, 0, 0)

    ids = np.array([r.id for r in rows])
    previous = [r.person_id for r in rows]
    matrix = np.vstack([from_blob(r.embedding) for r in rows])
    labels = DBSCAN(eps=eps, min_samples=min_samples, metric="cosine", algorithm="brute").fit_predict(matrix)

    # Najpierw największe klastry – one mają pierwszeństwo do "swoich" starych ID.
    clusters = [lab for lab, _ in Counter(lab for lab in labels if lab != -1).most_common()]
    claimed: set[int] = set()
    assignment: dict[int, int] = {}
    for label in clusters:
        members = np.flatnonzero(labels == label)
        votes = Counter(previous[i] for i in members if previous[i] is not None)
        person_id = next((pid for pid, _ in votes.most_common() if pid not in claimed), None)
        if person_id is None:
            person = Person()
            session.add(person)
            session.flush()
            person_id = person.id
        claimed.add(person_id)
        assignment[label] = person_id

    face_to_person = {
        int(ids[i]): (assignment[labels[i]] if labels[i] != -1 else None) for i in range(len(ids))
    }
    # Aktualizacja grupowa: po jednej instrukcji na osobę + jedna dla szumu.
    by_person: dict[Optional[int], list[int]] = {}
    for fid, pid in face_to_person.items():
        by_person.setdefault(pid, []).append(fid)
    for pid, fids in by_person.items():
        for chunk in range(0, len(fids), 900):
            session.execute(update(Face).where(Face.id.in_(fids[chunk : chunk + 900])).values(person_id=pid))
    session.execute(delete(Person).where(Person.id.not_in(claimed)))
    session.commit()
    noise = int((labels == -1).sum())
    return ClusterResult(faces=len(ids), persons=len(claimed), unassigned=noise)
