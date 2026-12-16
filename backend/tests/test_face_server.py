"""Serwer twarzy (face-server/server.py) z atrapą modelu + klient programu głównego.

Sprawdza kontrakt HTTP między maszynami: zmniejszanie obrazu, kolejność kanałów BGR,
filtrowanie twarzy, token, błędy pojedynczego zdjęcia i niedostępność serwera.
"""
from __future__ import annotations

import asyncio
import importlib.util
import sys
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from PIL import Image

from app.config import AIEndpoint
from app.services.faces import FaceClient, FaceImageError
from app.services.vlm import AIUnavailable

from .conftest import image_bytes, make_client, make_zip, wait_for_archives
from .fake_vlm import AppServer, FakeVLMServer, free_port
from .test_ai_stages import ai_settings, tinted, wait_idle

SERVER_FILE = Path(__file__).resolve().parents[2] / "face-server" / "server.py"
TOKEN = "sekret-twarzy"


def load_face_server():
    spec = importlib.util.spec_from_file_location("photoai_face_server", SERVER_FILE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # pydantic rozwiązuje adnotacje przez sys.modules
    spec.loader.exec_module(module)
    return module


face_server = load_face_server()


class StubModel:
    """Udaje insightface: zawsze 3 twarze – dobra, mało pewna i maleńka (w pikselach obrazu)."""

    def __init__(self) -> None:
        self.seen: list[tuple[int, int, float, float]] = []  # (szer, wys, średnia B, średnia R)
        v = np.random.default_rng(1).normal(size=512).astype(np.float32)
        self.embedding = v / np.linalg.norm(v)

    def get(self, bgr: np.ndarray):
        h, w = bgr.shape[:2]
        self.seen.append((w, h, float(bgr[..., 0].mean()), float(bgr[..., 2].mean())))
        face = lambda box, score: SimpleNamespace(bbox=np.array(box, dtype=np.float32), det_score=score, normed_embedding=self.embedding)
        return [
            face([0.1 * w, 0.1 * h, 0.3 * w, 0.5 * h], 0.92),
            face([0.6 * w, 0.1 * h, 0.8 * w, 0.5 * h], 0.30),  # za mała pewność
            face([0.0, 0.0, 10.0, 10.0], 0.95),               # za mała twarz
        ]


def start_server(model, port=None, token=TOKEN, factory=None):
    cfg = face_server.Config(token=token, model_name="buffalo_l")
    app = face_server.create_app(cfg, model_factory=factory or (lambda c: (model, ["CPUExecutionProvider"])))
    return AppServer(app, port=port)


def client_for(port: int, token: str = TOKEN, retries: int = 2) -> FaceClient:
    endpoint = AIEndpoint("127.0.0.1", port, "buffalo_l", api_key=token, timeout_s=10, max_side=1600)
    return FaceClient(endpoint, retries=retries, base_delay_s=0.05, min_score=0.6, min_size_px=40)


def write_red(path: Path, size=(2000, 1000)) -> Path:
    Image.new("RGB", size, (230, 20, 20)).save(path, "JPEG")
    return path


async def _detect(client: FaceClient, path: Path):
    try:
        return await client.detect(path)
    finally:
        await client.close()


def test_face_server_contract(tmp_path):
    model = StubModel()
    photo = write_red(tmp_path / "czerwone.jpg")
    with start_server(model) as srv:
        health = httpx.get(f"http://127.0.0.1:{srv.port}/health").json()
        assert health["model"] == "buffalo_l" and health["status"] in ("ok", "loading")

        client = client_for(srv.port)
        faces = asyncio.run(_detect(client, photo))
        assert client.available and client.server_model == "buffalo_l"

        # obraz zmniejszony do 1600 px, kanały w kolejności BGR (czerwony -> kanał 2)
        w, h, mean_b, mean_r = model.seen[-1]
        assert (w, h) == (1600, 800) and mean_r > 200 and mean_b < 50
        # zostaje tylko twarz pewna i dość duża; współrzędne względne
        assert len(faces) == 1
        f = faces[0]
        assert (f.x1, f.y1, f.x2, f.y2) == pytest.approx((0.1, 0.1, 0.3, 0.5), abs=1e-3)
        assert f.embedding.shape == (512,) and np.linalg.norm(f.embedding) == pytest.approx(1.0, abs=1e-5)
        assert np.allclose(f.embedding, model.embedding, atol=1e-6)

        # zły token: błąd konfiguracji -> AIUnavailable i powód widoczny w UI
        bad = client_for(srv.port, token="zly")
        with pytest.raises(AIUnavailable, match="401"):
            asyncio.run(_detect(bad, photo))
        assert not bad.available and "401" in bad.unavailable_reason

        # śmieci zamiast obrazu: błąd tylko tego zdjęcia
        r = httpx.post(f"http://127.0.0.1:{srv.port}/v1/faces", content=b"nie-obraz", headers={"Authorization": f"Bearer {TOKEN}"})
        assert r.status_code == 422

    broken = tmp_path / "uszkodzony.jpg"
    broken.write_bytes(b"\xff\xd8 to nie jest jpeg")
    with pytest.raises(FaceImageError):
        asyncio.run(_detect(client_for(free_port()), broken))


def test_face_server_model_failure_and_offline(tmp_path):
    photo = write_red(tmp_path / "a.jpg", (400, 300))

    def failing(cfg):
        raise RuntimeError("brak CUDA i CPU")

    with start_server(None, factory=failing) as srv:
        time.sleep(0.2)
        assert httpx.get(f"http://127.0.0.1:{srv.port}/health").json()["status"] == "error"
        client = client_for(srv.port)
        with pytest.raises(AIUnavailable, match="503"):
            asyncio.run(_detect(client, photo))

    client = client_for(free_port())  # nikt nie słucha
    with pytest.raises(AIUnavailable, match="nie odpowiada"):
        asyncio.run(_detect(client, photo))
    assert not client.available


def test_analysis_waits_for_face_server(settings, tmp_path):
    """Serwer twarzy wyłączony: zdjęcia czekają w kolejce. Po jego starcie analiza rusza sama."""
    port = free_port()
    with FakeVLMServer() as vlm:
        cfg = ai_settings(settings, vlm.port)
        cfg = replace(
            cfg,
            faces=AIEndpoint("127.0.0.1", port, "buffalo_l", api_key=TOKEN, timeout_s=5, max_side=1600),
            face_min_size_px=20,
            ai_offline_cooldown_s=0.3,
        )
        archive = make_zip(tmp_path / "las.zip", {"las.jpg": image_bytes(tinted(7, "green"))})
        with make_client(cfg) as c:
            aid = c.post("/api/archives", json={"paths": [str(archive)]}).json()["queued"][0]["id"]
            wait_for_archives(c, [aid])

            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                state = c.get("/api/pipeline").json()
                analysis = next(s for s in state["stages"] if s["name"] == "analysis")
                if analysis["offline_until"]:
                    break
                time.sleep(0.05)
            assert analysis["offline_until"] and analysis["queue"] == 1
            assert state["faces"]["url"] == f"http://127.0.0.1:{port}"
            assert not state["faces"]["available"] and "nie odpowiada" in state["faces"]["reason"]
            photo = c.get("/api/photos").json()["items"][0]
            assert photo["status"] == "PHOTO"  # nie zapisano analizy bez twarzy

            with start_server(StubModel(), port=port):
                wait_idle(c)
                photo = c.get(f"/api/photos/{photo['id']}").json()
                assert photo["status"] == "ANALYZED" and photo["faces_count"] == 1
                assert len(photo["faces"]) == 1
                assert c.get("/api/pipeline").json()["faces"]["available"]
