"""Etap 3: PHOTO | KEPT -> ANALYZED (twarze + lokalizacja/sceneria)."""
from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings
from ..models import Face, Photo, PhotoStatus, utcnow
from ..services.faces import ClusterResult, DetectedFace, FaceClient, FaceDetector, FaceImageError, cluster_faces, to_blob
from ..services.scene import SCENE_PROMPT, SCENE_SYSTEM, SceneAnswer, gps_folder
from ..services.vlm import AIBadResponse, VisionClient, encode_image
from .base import BackgroundStage

if TYPE_CHECKING:
    from .pipeline import Pipeline

log = logging.getLogger(__name__)

ANALYSIS_STATUSES = (PhotoStatus.PHOTO, PhotoStatus.KEPT)


def faces_pending_filter():
    """Zdjęcia już przeanalizowane, na których nie szukano twarzy (np. serwer twarzy był wyłączony)."""
    return (Photo.status == PhotoStatus.ANALYZED, Photo.faces_count.is_(None))
CLUSTER_EVERY_FACES = 300  # przy długiej kolejce grupuj osoby co tyle nowych twarzy...
CLUSTER_EVERY_FRACTION = 0.1  # ...ale nie częściej niż co 10% wszystkich (przebieg kosztuje O(n²))


@dataclass
class _Job:
    id: int
    path: str
    name: str
    lat: Optional[float]
    lon: Optional[float]


class AnalysisWorker(BackgroundStage):
    name = "analysis"

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        pipeline: "Pipeline",
        client: Optional[VisionClient] = None,
        face_engine: Optional[FaceDetector] = None,
    ):
        super().__init__(settings, session_factory, pipeline)
        self.enabled = settings.analysis_enabled
        self._owns_client = client is None  # cudzych klientów (testy) nie zamykamy – przeżyją restart etapu
        self._owns_faces = face_engine is None
        self.client = client or VisionClient(settings.analysis, settings.ai_retries, settings.ai_retry_base_delay_s)
        self.faces: Optional[FaceDetector] = None
        if settings.faces_enabled:
            self.faces = face_engine or FaceClient(
                settings.faces,
                settings.ai_retries,
                settings.ai_retry_base_delay_s,
                settings.face_min_score,
                settings.face_min_size_px,
            )
        self._new_faces = 0
        self._cluster_lock = threading.Lock()
        self.last_cluster: Optional[ClusterResult] = None

    async def on_stop(self) -> None:
        if self._owns_client:
            await self.client.close()
        if self.faces is not None and self._owns_faces:
            await self.faces.close()

    # --- baza (wątki) ----------------------------------------------------------
    def _next_batch(self) -> list[_Job]:
        limit = max(1, self.settings.analysis.concurrency) * 2
        with self.session_factory() as s:
            rows = s.execute(
                select(Photo.id, Photo.current_path, Photo.path_in_archive, Photo.gps_latitude, Photo.gps_longitude)
                .where(Photo.status.in_(ANALYSIS_STATUSES))
                .order_by(Photo.id)
                .limit(limit)
            ).all()
        return [_Job(r.id, r.current_path, r.path_in_archive, r.gps_latitude, r.gps_longitude) for r in rows]

    def _next_faces_batch(self) -> list[_Job]:
        limit = max(1, self.settings.faces.concurrency) * 4
        with self.session_factory() as s:
            rows = s.execute(
                select(Photo.id, Photo.current_path, Photo.path_in_archive)
                .where(*faces_pending_filter())
                .order_by(Photo.id)
                .limit(limit)
            ).all()
        return [_Job(r.id, r.current_path, r.path_in_archive, None, None) for r in rows]

    def _save_faces(self, job: _Job, faces: list[DetectedFace], error: Optional[str]) -> None:
        """Same twarze dla zdjęcia już przeanalizowanego – miejsce i sceneria zostają bez zmian."""
        with self.session_factory() as s:
            values = {"faces_count": len(faces), "updated_at": utcnow()}
            if error:
                values["ai_error"] = error
            updated = s.execute(
                update(Photo).where(Photo.id == job.id, *faces_pending_filter()).values(**values)
            ).rowcount
            if updated:
                s.execute(delete(Face).where(Face.photo_id == job.id))
                for f in faces:
                    s.add(Face(photo_id=job.id, x1=f.x1, y1=f.y1, x2=f.x2, y2=f.y2, det_score=f.det_score, embedding=to_blob(f.embedding)))
            s.commit()

    def reset_faces(self) -> int:
        """„Znajdź twarze od nowa”: wszystkie przeanalizowane zdjęcia wracają do wykrywania twarzy.
        Dotychczasowe twarze zostają, dopóki zdjęcie nie zostanie sprawdzone ponownie."""
        with self.session_factory() as s:
            count = s.execute(
                update(Photo).where(Photo.status == PhotoStatus.ANALYZED).values(faces_count=None)
            ).rowcount
            s.commit()
        self.notify()
        return count or 0

    def _save(
        self,
        job: _Job,
        faces: Optional[list[DetectedFace]],
        location: str,
        scene: Optional[str],
        description: Optional[str],
        error: Optional[str],
    ) -> None:
        with self.session_factory() as s:
            updated = s.execute(
                update(Photo)
                .where(Photo.id == job.id, Photo.status.in_(ANALYSIS_STATUSES))
                .values(
                    status=PhotoStatus.ANALYZED,
                    location_name=location,
                    scene=scene,
                    scene_description=description,
                    faces_count=None if faces is None else len(faces),
                    analyzed_at=utcnow(),
                    ai_error=error,
                    updated_at=utcnow(),
                )
            ).rowcount
            if updated:
                s.execute(delete(Face).where(Face.photo_id == job.id))
                for f in faces or []:
                    s.add(
                        Face(
                            photo_id=job.id,
                            x1=f.x1, y1=f.y1, x2=f.x2, y2=f.y2,
                            det_score=f.det_score,
                            embedding=to_blob(f.embedding),
                        )
                    )
            s.commit()

    def recluster(self) -> ClusterResult:
        """Grupowanie twarzy w osoby (wywoływane też z API)."""
        with self._cluster_lock, self.session_factory() as s:
            result = cluster_faces(s, self.settings.face_cluster_eps, self.settings.face_cluster_min_samples)
        self._new_faces = 0
        self.last_cluster = result
        log.info("Osoby: %s (twarzy: %s, bez osoby: %s)", result.persons, result.faces, result.unassigned)
        return result

    # --- przetwarzanie ---------------------------------------------------------
    async def step(self) -> bool:
        batch = await asyncio.to_thread(self._next_batch)
        if not batch:
            if self.faces is not None and (faces_batch := await asyncio.to_thread(self._next_faces_batch)):
                results = await asyncio.gather(*(self._faces_only(job) for job in faces_batch), return_exceptions=True)
                for r in results:
                    if isinstance(r, BaseException):
                        raise r
                total = self.last_cluster.faces if self.last_cluster else 0
                if self._new_faces >= max(CLUSTER_EVERY_FACES, int(total * CLUSTER_EVERY_FRACTION)):
                    self.current = "grupowanie osób"
                    await asyncio.to_thread(self.recluster)
                return True
            if self._new_faces:
                await asyncio.to_thread(self.recluster)
            return False
        results = await asyncio.gather(*(self._one(job) for job in batch), return_exceptions=True)
        for r in results:
            if isinstance(r, BaseException):
                raise r
        queue_drained = not await asyncio.to_thread(self._next_batch)
        total = self.last_cluster.faces if self.last_cluster else 0
        every = max(CLUSTER_EVERY_FACES, int(total * CLUSTER_EVERY_FRACTION))
        if self._new_faces and (queue_drained or self._new_faces >= every):
            self.current = "grupowanie osób"
            await asyncio.to_thread(self.recluster)
        return True

    async def _one(self, job: _Job) -> None:
        self.current = Path(job.name).name
        path = Path(job.path)
        if not path.is_file():
            await asyncio.to_thread(self._save, job, [], "inne", None, None, "Brak pliku na dysku")
            return

        faces: Optional[list[DetectedFace]] = None
        error: Optional[str] = None
        if self.faces is not None:
            # Serwer twarzy nie odpowiada -> AIUnavailable leci wyżej: etap czeka, zdjęcie zostaje w kolejce.
            try:
                faces = await self.faces.detect(path)
            except FaceImageError as exc:  # to jedno zdjęcie – analiza idzie dalej bez twarzy
                error = f"Twarze: {exc}"[:300]
                faces = []

        scene = description = None
        if job.lat is not None and job.lon is not None:
            location = await asyncio.to_thread(gps_folder, job.lat, job.lon)
        else:
            try:
                image = await asyncio.to_thread(encode_image, path, self.settings.analysis.max_side)
                answer = await self.client.ask_json(
                    system=SCENE_SYSTEM,
                    prompt=SCENE_PROMPT,
                    image_data_url=image,
                    schema_name="scene",
                    model=SceneAnswer,
                    max_tokens=200,
                )
                location = scene = answer.folder_name
                description = answer.description.strip()[:300]
            except AIBadResponse as exc:
                location, error = "inne", f"Sceneria: {exc}"[:300]
            except (OSError, ValueError) as exc:  # obraz nie do odczytu
                location, error = "inne", f"Sceneria: {type(exc).__name__}: {exc}"[:300]

        await asyncio.to_thread(self._save, job, faces, location, scene, description, error)
        self._new_faces += len(faces or [])

    async def _faces_only(self, job: _Job) -> None:
        assert self.faces is not None
        self.current = Path(job.name).name
        path = Path(job.path)
        error = None
        if not path.is_file():
            faces, error = [], "Brak pliku na dysku"
        else:
            try:
                faces = await self.faces.detect(path)  # AIUnavailable -> etap czeka
            except FaceImageError as exc:
                faces, error = [], f"Twarze: {exc}"[:300]
        await asyncio.to_thread(self._save_faces, job, faces, error)
        # zdjęcie bez twarzy też liczymy – po ostatnim trzeba przegrupować osoby
        self._new_faces += max(1, len(faces))
