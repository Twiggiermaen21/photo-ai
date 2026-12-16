"""Etap 3: twarze z serwera na innej maszynie (face-server/, insightface) i grupowanie osób (DBSCAN).

Ciężki model działa na maszynie z GPU w LAN. Tutaj zostaje tylko lekka część:
wysłanie zmniejszonego zdjęcia, odbiór ramek + embeddingów i grupowanie w osoby.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Protocol

import httpx
import numpy as np
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from ..config import AIEndpoint
from ..models import Face, Person
from .vlm import AIUnavailable, jpeg_bytes

log = logging.getLogger(__name__)

EMBEDDING_DIM = 512
SERVER_API_VERSION = 1


@dataclass(frozen=True)
class DetectedFace:
    x1: float  # współrzędne względne 0..1
    y1: float
    x2: float
    y2: float
    det_score: float
    embedding: np.ndarray  # float32[512], L2-znormalizowany


class FaceImageError(Exception):
    """Tego jednego zdjęcia nie da się przeanalizować (serwer go nie odczytał, plik uszkodzony)."""


class FaceDetector(Protocol):
    """Interfejs używany przez etap analizy (w testach podmieniany)."""

    available: bool
    unavailable_reason: Optional[str]

    async def detect(self, path: Path) -> list[DetectedFace]: ...

    async def close(self) -> None: ...


# Statusy, przy których warto ponowić: serwer przeciążony, restartuje się albo ładuje model.
_RETRY_STATUS = {429, 502, 503, 504}


class FaceClient:
    """Klient serwera twarzy. Ponawia błędy sieci; gdy serwer nie odpowiada – AIUnavailable
    (etap robi przerwę, zdjęcie czeka w kolejce, nic nie jest zapisywane bez twarzy)."""

    def __init__(self, endpoint: AIEndpoint, retries: int, base_delay_s: float, min_score: float, min_size_px: int):
        self.endpoint = endpoint
        self.url = f"{endpoint.scheme}://{endpoint.host}:{endpoint.port}"
        self.retries = max(1, retries)
        self.base_delay_s = base_delay_s
        self.min_score = min_score
        self.min_size_px = min_size_px
        headers = {"Authorization": f"Bearer {endpoint.api_key}"} if endpoint.api_key else {}
        self._http = httpx.AsyncClient(base_url=self.url, timeout=endpoint.timeout_s, headers=headers)
        self._semaphore = asyncio.Semaphore(max(1, endpoint.concurrency))
        self.unavailable_reason: Optional[str] = None
        self.server_model: Optional[str] = None

    @property
    def available(self) -> bool:
        return self.unavailable_reason is None

    async def close(self) -> None:
        await self._http.aclose()

    def _offline(self, reason: str) -> AIUnavailable:
        self.unavailable_reason = reason[:300]
        return AIUnavailable(reason)

    async def detect(self, path: Path) -> list[DetectedFace]:
        try:
            body = await asyncio.to_thread(jpeg_bytes, path, self.endpoint.max_side, 90)
        except (OSError, ValueError) as exc:
            raise FaceImageError(f"{type(exc).__name__}: {exc}") from exc
        payload = await self._post(body)
        faces = self._parse(payload)
        self.unavailable_reason = None
        return faces

    async def _post(self, body: bytes) -> dict:
        last: Optional[str] = None
        for attempt in range(1, self.retries + 1):
            try:
                async with self._semaphore:
                    r = await self._http.post("/v1/faces", content=body, headers={"Content-Type": "image/jpeg"})
            except httpx.TransportError as exc:  # brak połączenia, timeout
                last = f"{type(exc).__name__}: {exc}"
            else:
                if r.status_code == 200:
                    try:
                        return r.json()
                    except ValueError as exc:
                        raise FaceImageError(f"Serwer twarzy zwrócił niepoprawny JSON: {r.text[:120]!r}") from exc
                detail = _detail(r)
                if r.status_code in (400, 413, 422):
                    raise FaceImageError(f"HTTP {r.status_code}: {detail}")
                if r.status_code not in _RETRY_STATUS:  # 401/403/404 – zła konfiguracja, ponawianie nic nie da
                    raise self._offline(f"Serwer twarzy {self.url}: HTTP {r.status_code}: {detail}")
                last = f"HTTP {r.status_code}: {detail}"
            if attempt < self.retries:
                delay = self.base_delay_s * 2 ** (attempt - 1)
                log.warning("Serwer twarzy %s: %s – ponowienie %s/%s za %.1fs", self.url, last, attempt, self.retries - 1, delay)
                await asyncio.sleep(delay)
        raise self._offline(f"Serwer twarzy {self.url} nie odpowiada: {last}")

    def _parse(self, payload: dict) -> list[DetectedFace]:
        try:
            if payload.get("api_version", SERVER_API_VERSION) != SERVER_API_VERSION:
                raise self._offline(
                    f"Serwer twarzy {self.url} ma inną wersję API ({payload.get('api_version')}) – zaktualizuj face-server"
                )
            self.server_model = payload.get("model")
            width, height = float(payload["width"]), float(payload["height"])
            faces: list[DetectedFace] = []
            for f in payload["faces"]:
                x1, y1, x2, y2 = (float(v) for v in f["bbox"])
                score = float(f["det_score"])
                if score < self.min_score or min(x2 - x1, y2 - y1) < self.min_size_px:
                    continue
                emb = np.frombuffer(base64.b64decode(f["embedding"], validate=True), dtype="<f4").astype(np.float32)
                if emb.shape[0] != EMBEDDING_DIM or not np.all(np.isfinite(emb)):
                    continue
                norm = float(np.linalg.norm(emb))
                if norm == 0:
                    continue
                faces.append(
                    DetectedFace(
                        x1=max(0.0, x1 / width),
                        y1=max(0.0, y1 / height),
                        x2=min(1.0, x2 / width),
                        y2=min(1.0, y2 / height),
                        det_score=score,
                        embedding=emb / norm,
                    )
                )
            return faces
        except (KeyError, TypeError, ValueError, ZeroDivisionError, binascii.Error) as exc:
            raise FaceImageError(f"Niezrozumiała odpowiedź serwera twarzy: {type(exc).__name__}: {exc}") from exc


def _detail(r: httpx.Response) -> str:
    try:
        data = r.json()
        if isinstance(data, dict) and isinstance(data.get("detail"), str):
            return data["detail"][:200]
    except ValueError:
        pass
    return r.text[:200] or r.reason_phrase


def to_blob(embedding: np.ndarray) -> bytes:
    return np.asarray(embedding, dtype=np.float32).tobytes()


def from_blob(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)


@dataclass(frozen=True)
class ClusterResult:
    faces: int
    persons: int
    unassigned: int


def dbscan_cosine(
    x: np.ndarray, eps: float, min_samples: int, budget_bytes: int = 48 * 1024**2
) -> np.ndarray:
    """DBSCAN (metryka kosinusowa) o stałym zużyciu pamięci, wynik jak sklearn.cluster.DBSCAN.

    sklearn trzyma listy wszystkich sąsiadów każdego punktu – gdy jedna osoba jest na
    12 000 zdjęć, to ~144 mln par i ponad 2 GB RAM. Tu macierz podobieństw liczymy
    porcjami wierszy, a klastry (spójne składowe grafu rdzeni) łączymy od razu przez
    connected_components, bez zapamiętywania par. Pamięć: ~budget_bytes + O(n).

    x – wiersze L2-znormalizowane (odległość kosinusowa = 1 - iloczyn skalarny).
    Zwraca etykiety 0..k-1 (kolejność pierwszego wystąpienia) i -1 dla szumu.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    n = len(x)
    if n == 0:
        return np.empty(0, dtype=np.int64)
    x = np.ascontiguousarray(x, dtype=np.float32)
    threshold = np.float32(1.0 - eps)
    # na komórkę porcji, w najgorszym razie (wszyscy sąsiadami): podobieństwo float32 + maska
    # + indeksy pary (2 x int64) + ich składowe (2 x int64) + kopia do unique ≈ 56 B
    rows_per_chunk = int(max(16, min(n, budget_bytes // max(1, n * 56))))

    def chunks():
        for start in range(0, n, rows_per_chunk):
            stop = min(n, start + rows_per_chunk)
            yield start, stop, (x[start:stop] @ x.T) >= threshold

    # Rdzeń: co najmniej min_samples punktów w promieniu eps (łącznie z samym sobą).
    if min_samples <= 2:
        core = None  # liczymy w tym samym przebiegu: krawędź i≠j oznacza, że oba końce są rdzeniami
    else:
        counts = np.zeros(n, dtype=np.int64)
        for start, stop, mask in chunks():
            counts[start:stop] = mask.sum(axis=1)
        core = counts >= min_samples

    comp = np.arange(n)                       # bieżąca składowa każdego punktu
    is_core = np.zeros(n, dtype=bool) if core is None else core
    border_of = np.full(n, -1, dtype=np.int64)  # dla punktów brzegowych: sąsiedni rdzeń
    for start, stop, mask in chunks():
        rows_idx = np.arange(start, stop)
        if core is None:
            row_counts = mask.sum(axis=1)
            is_core[start:stop] = row_counts >= min_samples
            edges = mask
        else:
            edges = mask & core[None, :] & core[start:stop, None]
            # brzeg: nie-rdzeń z rdzeniem w sąsiedztwie -> klaster pierwszego takiego rdzenia
            non_core = ~core[start:stop]
            if non_core.any():
                near_core = mask[non_core] & core[None, :]
                has = near_core.any(axis=1)
                border_of[rows_idx[non_core][has]] = near_core[has].argmax(axis=1)
        r, c = np.nonzero(edges)
        a, b = comp[r + start], comp[c]
        keep = a != b
        if keep.any():
            pairs = np.unique(np.stack([a[keep], b[keep]], axis=1), axis=0)
            graph = coo_matrix((np.ones(len(pairs), dtype=np.int8), (pairs[:, 0], pairs[:, 1])), shape=(n, n))
            _, merged = connected_components(graph, directed=False)
            comp = merged[comp]
        del mask, edges, r, c, a, b

    labels = np.full(n, -1, dtype=np.int64)
    mapping: dict[int, int] = {}
    for i in np.flatnonzero(is_core):
        labels[i] = mapping.setdefault(int(comp[i]), len(mapping))
    for i in np.flatnonzero((border_of >= 0) & ~is_core):
        labels[i] = labels[border_of[i]]
    return labels


def _load_embeddings(session: Session) -> tuple[np.ndarray, list[Optional[int]], np.ndarray]:
    """Embeddingi prosto do jednej macierzy float32 (strumieniowo, bez listy blobów w RAM)."""
    total = session.scalar(select(func.count()).select_from(Face)) or 0
    ids = np.empty(total, dtype=np.int64)
    matrix = np.empty((total, EMBEDDING_DIM), dtype=np.float32)
    previous: list[Optional[int]] = []
    i = 0
    result = session.execute(
        select(Face.id, Face.person_id, Face.embedding).order_by(Face.id).execution_options(yield_per=2000)
    )
    for row in result:
        if i >= total:  # twarze dopisane w trakcie – złapie je następny przebieg
            break
        ids[i] = row.id
        matrix[i] = from_blob(row.embedding)
        previous.append(row.person_id)
        i += 1
    return ids[:i], previous, matrix[:i]


def cluster_faces(session: Session, eps: float, min_samples: int) -> ClusterResult:
    """Grupuje wszystkie twarze w osoby (DBSCAN, metryka kosinusowa, stała pamięć).

    Numery osób są stabilne: nowy klaster przejmuje ID osoby, do której należała
    większość jego twarzy w poprzednim przebiegu. Twarze "szum" (-1) nie mają osoby.
    """
    ids, previous, matrix = _load_embeddings(session)
    if not len(ids):
        session.execute(delete(Person))
        session.commit()
        return ClusterResult(0, 0, 0)

    labels = dbscan_cosine(matrix, eps=eps, min_samples=min_samples)
    del matrix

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
