"""Etapy 2 i 3 + poczekalnia + segregacja, z fałszywym serwerem VLM i fałszywym silnikiem twarzy."""
from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.config import AIEndpoint
from app.services.faces import DetectedFace

from .conftest import exif_with, image_bytes, make_client, make_zip, smooth_image, wait_for_archives
from .fake_vlm import FakeVLMServer

TINTS = {"green": (40, 200, 60), "red": (220, 40, 40), "blue": (40, 60, 220), "gray": (128, 128, 128)}


def tinted(seed: int, tint: str, size=(900, 600)) -> Image.Image:
    """Wzór z ziarna (różny pHash) + mocny kolor (decyzja fałszywego modelu)."""
    return Image.blend(smooth_image(seed, size), Image.new("RGB", size, TINTS[tint]), 0.65)


class FakeFaces:
    """Silnik twarzy: zdjęcia z 'anna' w nazwie mają tę samą twarz, z 'tomek' – inną."""

    available = True
    unavailable_reason = None

    def __init__(self) -> None:
        rng = np.random.default_rng(0)
        self.people = {}
        for name in ("anna", "tomek"):
            v = rng.normal(size=512).astype(np.float32)
            self.people[name] = v / np.linalg.norm(v)
        self.calls = 0

    async def close(self) -> None:
        pass

    async def detect(self, path: Path) -> list[DetectedFace]:
        self.calls += 1
        found = []
        for name, emb in self.people.items():
            if name in path.name:
                noise = np.random.default_rng(abs(hash(path.name)) % 2**32).normal(scale=0.01, size=512)
                e = (emb + noise).astype(np.float32)
                found.append(DetectedFace(0.1, 0.1, 0.3, 0.4, 0.99, e / np.linalg.norm(e)))
        return found


def ai_settings(settings, port: int):
    endpoint = AIEndpoint("127.0.0.1", port, "fake-model", concurrency=2)
    return replace(
        settings,
        triage_enabled=True,
        analysis_enabled=True,
        faces_enabled=True,
        triage=endpoint,
        analysis=replace(endpoint, model="fake-model-big", max_side=1024, concurrency=1),
        ai_retries=3,
        ai_retry_base_delay_s=0.05,
        ai_offline_cooldown_s=0.3,
        person_min_photos=2,
    )


def wait_idle(client, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = client.get("/api/pipeline").json()
        queues = {s["name"]: s["queue"] for s in state["stages"]}
        if not any(queues.values()) and not any(s["current"] for s in state["stages"]):
            return state
        time.sleep(0.1)
    raise AssertionError(f"Pipeline nie skończył: {state}")


def by_name(client) -> dict[str, dict]:
    items = client.get("/api/photos", params={"limit": 1000}).json()["items"]
    return {Path(p["path_in_archive"]).name: p for p in items}


def build_zip(tmp_path: Path) -> Path:
    chat = image_bytes(tinted(2, "red"))
    return make_zip(
        tmp_path / "telefon.zip",
        {
            "DCIM/anna_krakow.jpg": image_bytes(
                tinted(1, "green"), exif=exif_with(date="2020:05:01 12:00:00", gps=(50.0614, 19.9366))
            ),
            "DCIM/anna_tomek_gory.jpg": image_bytes(tinted(5, "green"), exif=exif_with(date="2021:08:15 09:30:00")),
            "DCIM/tomek_bez_daty.jpg": image_bytes(tinted(6, "green")),
            "Screenshots/czat.png": chat,
            "Screenshots/czat_kopia.png": chat,
            "Notatki/paragon.jpg": image_bytes(tinted(3, "blue")),
            "Inne/zagadka.jpg": image_bytes(tinted(4, "gray")),
        },
    )


def test_full_ai_pipeline(settings, tmp_path):
    with FakeVLMServer() as vlm:
        vlm.state.fail_next = 2  # chwilowe zerwanie LAN – klient ponawia
        cfg = ai_settings(settings, vlm.port)
        with make_client(cfg, face_engine=FakeFaces()) as c:
            aid = c.post("/api/archives", json={"paths": [str(build_zip(tmp_path))]}).json()["queued"][0]["id"]
            wait_for_archives(c, [aid])
            wait_idle(c)
            p = by_name(c)

            # --- Etap 2: pliki rozłożone do Zdjecia / Kosz/<kategoria> / Powtorzenia ---
            helper = tmp_path.resolve() / "PhotoAI"
            assert Path(p["czat.png"]["current_path"]) == helper / "Kosz" / "Zrzuty_ekranu" / "telefon" / "Screenshots" / "czat.png"
            assert Path(p["paragon.jpg"]["current_path"]).parent == helper / "Kosz" / "Notatki_i_paragony" / "telefon" / "Notatki"
            assert Path(p["czat_kopia.png"]["current_path"]).is_relative_to(helper / "Powtorzenia")
            assert Path(p["anna_krakow.jpg"]["current_path"]).is_relative_to(helper / "Zdjecia")
            assert Path(p["zagadka.jpg"]["current_path"]).is_relative_to(helper / "Oczekujace")
            assert p["czat.png"]["status"] == "TRASH_CANDIDATE" and p["czat.png"]["category"] == "SCREENSHOT_CHAT"
            assert p["czat_kopia.png"]["status"] == "DUPLICATE"
            assert p["paragon.jpg"]["category"] == "DOCUMENT_NOTE"
            assert p["zagadka.jpg"]["status"] == "NEW" and p["zagadka.jpg"]["triage_attempts"] == 3
            assert c.get("/api/stats").json()["triage_failed"] == 1
            triage_calls = [r for r in vlm.state.requests if r["model"] == "fake-model"]
            assert triage_calls[0]["response_format"]["type"] == "json_schema"
            assert all(max(size) == 768 for model, size in vlm.state.image_sizes if model == "fake-model")
            assert all(max(size) <= 1024 for model, size in vlm.state.image_sizes if model == "fake-model-big")

            # --- Etap 3 ---
            krakow = p["anna_krakow.jpg"]
            assert krakow["status"] == "ANALYZED" and krakow["location_name"] == "krakow"
            assert krakow["scene"] is None  # GPS -> bez pytania VLM
            gory = p["anna_tomek_gory.jpg"]
            assert gory["location_name"] == "gory" and gory["scene_description"] == "szczyty w chmurach"
            assert gory["faces_count"] == 2
            persons = c.get("/api/persons").json()
            assert sorted(x["photos"] for x in persons) == [2, 2]
            anna = next(x for x in persons if gory["id"] in x["sample_photo_ids"] and krakow["id"] in x["sample_photo_ids"])
            assert c.get("/api/photos", params={"person_id": anna["id"]}).json()["total"] == 2

            # --- Poczekalnia ---
            counts = c.get("/api/review/counts").json()
            assert counts == {"all": 3, "SCREENSHOT_CHAT": 1, "DOCUMENT_NOTE": 1, "MEME_OTHER": 0, "DUPLICATE": 1, "UNREADABLE": 0, "RECHECK": 0}
            assert sorted(c.get("/api/review/ids", params={"filter": "all"}).json()["ids"]) == sorted(
                [p["czat.png"]["id"], p["czat_kopia.png"]["id"], p["paragon.jpg"]["id"]]
            )

            kept = c.post("/api/review/keep", json={"ids": [p["czat.png"]["id"], krakow["id"]]}).json()
            assert kept == {"changed": 1, "skipped": 1, "failed": []}  # krakow nie jest w poczekalni
            wait_idle(c)
            czat = c.get(f"/api/photos/{p['czat.png']['id']}").json()
            assert czat["status"] == "ANALYZED" and czat["kept_by_user"] is True
            assert Path(czat["current_path"]) == helper / "Zdjecia" / "telefon" / "Screenshots" / "czat.png"  # z Kosza do Zdjec
            assert not Path(p["czat.png"]["current_path"]).exists()

            assert c.post("/api/review/delete", json={"ids": [p["paragon.jpg"]["id"]]}).status_code == 422  # brak confirm
            paragon_file = Path(p["paragon.jpg"]["current_path"])
            assert paragon_file.is_file()
            r = c.post(
                "/api/review/delete",
                json={"ids": [p["paragon.jpg"]["id"], p["czat_kopia.png"]["id"], krakow["id"]], "confirm": True},
            ).json()
            assert r["changed"] == 2 and r["skipped"] == 1  # zdjęcia ANALYZED nie da się usunąć
            assert not paragon_file.exists()
            assert Path(krakow["current_path"]).is_file()
            assert c.get(f"/api/photos/{p['paragon.jpg']['id']}").json()["status"] == "DELETED"

            # --- Segregacja ---
            out = c.post("/api/pipeline/organize").json()
            assert out["sorted_new"] == 4 and out["persons"] == 2
            helper = tmp_path.resolve() / "PhotoAI"
            root = helper / "Posortowane"
            assert out["sorted_dirs"] == [str(root)]
            assert (root / "2020" / "05" / "krakow" / "anna_krakow.jpg").is_file()
            assert (root / "2021" / "08" / "gory" / "anna_tomek_gory.jpg").is_file()
            # zdjęcia bez daty EXIF -> data wpisu w ZIP; bez niej -> Bez_daty
            assert len(list((root / "Osoby").glob("*/*.jpg"))) == 4
            assert c.post("/api/pipeline/organize").json()["already_sorted"] == 4

            # --- Ponowna próba dla zdjęć z niepoprawnym JSON-em ---
            assert c.post("/api/pipeline/retry-failed-triage").json() == {"requeued": 1}


def test_ai_offline_then_recovers(settings, tmp_path):
    with FakeVLMServer() as vlm:
        vlm.state.fail_next = 10**6  # serwer AI "wyłączony"
        cfg = replace(ai_settings(settings, vlm.port), analysis_enabled=False)
        zp = make_zip(tmp_path / "a.zip", {"x.jpg": image_bytes(tinted(1, "green"))})
        with make_client(cfg) as c:
            wait_for_archives(c, [c.post("/api/archives", json={"paths": [str(zp)]}).json()["queued"][0]["id"]])
            deadline = time.monotonic() + 10
            while True:
                triage = next(s for s in c.get("/api/pipeline").json()["stages"] if s["name"] == "triage")
                if triage["offline_until"]:
                    break
                assert time.monotonic() < deadline
                time.sleep(0.05)
            assert "nie odpowiada" in triage["last_error"]
            assert by_name(c)["x.jpg"]["status"] == "NEW"  # nic nie zostało oznaczone na ślepo

            vlm.state.fail_next = 0  # LAN wraca
            deadline = time.monotonic() + 10
            while by_name(c)["x.jpg"]["status"] != "PHOTO":
                assert time.monotonic() < deadline
                time.sleep(0.05)


def test_pause_persists_and_resume(settings, tmp_path):
    zp = make_zip(tmp_path / "a.zip", {"x.jpg": image_bytes(smooth_image(1))})
    with make_client(settings) as c:
        assert c.post("/api/pipeline/pause").status_code == 204
        aid = c.post("/api/archives", json={"paths": [str(zp)]}).json()["queued"][0]["id"]
        time.sleep(0.5)
        assert c.get(f"/api/archives/{aid}").json()["status"] == "PENDING"
    with make_client(settings) as c:  # restart – pauza nadal obowiązuje
        assert c.get("/api/pipeline").json()["paused"] is True
        c.post("/api/pipeline/resume")
        (a,) = wait_for_archives(c, [aid])
        assert a["status"] == "DONE"


def test_unreadable_files_in_review(client, tmp_path):
    zp = make_zip(tmp_path / "a.zip", {"zepsute.jpg": b"\xff\xd8\xff nie obraz"})
    wait_for_archives(client, [client.post("/api/archives", json={"paths": [str(zp)]}).json()["queued"][0]["id"]])
    page = client.get("/api/review", params={"filter": "UNREADABLE"}).json()
    assert page["total"] == 1
    pid = page["items"][0]["id"]
    assert client.post("/api/review/keep", json={"ids": [pid]}).json()["changed"] == 0
    assert client.post("/api/review/delete", json={"ids": [pid], "confirm": True}).json()["changed"] == 1


@pytest.mark.parametrize(
    "text, expected",
    [
        ('{"a": 1}', {"a": 1}),
        ('<think>hmm {"x": 0}</think>\n{"a": 1}', {"a": 1}),
        ('Oto wynik:\n```json\n{"a": 1}\n```', {"a": 1}),
    ],
)
def test_extract_json(text, expected):
    from app.services.vlm import extract_json

    assert extract_json(text) == expected


def test_safe_folder_name():
    from app.services.scene import safe_folder_name

    assert safe_folder_name("Łódź Kaliska") == "lodz_kaliska"
    assert safe_folder_name("../../etc") == "etc"
    assert safe_folder_name("???") == "inne"


def test_faces_found_later_without_asking_vlm_again(settings, tmp_path):
    """Analiza bez twarzy, potem włączenie serwera twarzy: twarze są doszukiwane same,
    a model scenerii nie jest pytany drugi raz. „Znajdź twarze od nowa” powtarza wykrywanie."""
    with FakeVLMServer() as vlm:
        cfg = replace(ai_settings(settings, vlm.port), faces_enabled=False)
        engine = FakeFaces()
        with make_client(cfg, face_engine=engine) as c:
            aid = c.post("/api/archives", json={"paths": [str(build_zip(tmp_path))]}).json()["queued"][0]["id"]
            wait_for_archives(c, [aid])
            wait_idle(c)
            p = by_name(c)
            gory = p["anna_tomek_gory.jpg"]
            assert gory["status"] == "ANALYZED" and gory["faces_count"] is None and gory["location_name"] == "gory"
            assert c.get("/api/persons").json() == []
            assert c.post("/api/pipeline/redetect-faces").status_code == 409  # twarze wyłączone
            scene_calls = sum(1 for r in vlm.state.requests if r["model"] == "fake-model-big")

            assert c.put("/api/settings", json={"changes": {"faces_enabled": True}}).json()["restarted"] == ["analysis"]
            wait_idle(c)
            p = by_name(c)
            assert p["anna_tomek_gory.jpg"]["faces_count"] == 2
            assert p["anna_tomek_gory.jpg"]["location_name"] == "gory"
            assert p["tomek_bez_daty.jpg"]["faces_count"] == 1
            assert sorted(x["photos"] for x in c.get("/api/persons").json()) == [2, 2]
            assert sum(1 for r in vlm.state.requests if r["model"] == "fake-model-big") == scene_calls

            detected_before = engine.calls
            queued = c.post("/api/pipeline/redetect-faces").json()["queued"]
            assert queued == sum(1 for x in p.values() if x["status"] == "ANALYZED")
            wait_idle(c)
            p = by_name(c)
            assert p["anna_tomek_gory.jpg"]["faces_count"] == 2
            assert sorted(x["photos"] for x in c.get("/api/persons").json()) == [2, 2]
            assert sum(1 for r in vlm.state.requests if r["model"] == "fake-model-big") == scene_calls
            assert engine.calls >= detected_before + queued


def _wait_recheck(c, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        summary = c.get("/api/recheck").json()
        stage = next(s for s in c.get("/api/pipeline").json()["stages"] if s["name"] == "recheck")
        if not summary["pending"] and not stage["current"]:
            return summary
        time.sleep(0.1)
    raise AssertionError(f"Drugi przegląd nie skończył: {summary}")


def test_recheck_moves_junk_from_good_photos_to_review(settings, tmp_path):
    """Zakładka 4: dobre zdjęcia jeszcze raz przez model. Śmieć trafia do poczekalni i znika z Posortowane/,
    zdjęcia zachowane przez użytkownika nie są sprawdzane, próg pewności działa bez restartu."""
    bright = Image.blend(smooth_image(9, (900, 600)), Image.new("RGB", (900, 600), (190, 245, 190)), 0.85)
    zip_path = make_zip(
        tmp_path / "tel.zip",
        {
            "las.jpg": image_bytes(tinted(1, "green")),
            "rzeka.jpg": image_bytes(tinted(5, "green")),
            "kartka.jpg": image_bytes(bright),
            "czat.png": image_bytes(tinted(2, "red")),
        },
    )
    with FakeVLMServer() as vlm:
        cfg = replace(ai_settings(settings, vlm.port), faces_enabled=False)
        with make_client(cfg) as c:
            aid = c.post("/api/archives", json={"paths": [str(zip_path)]}).json()["queued"][0]["id"]
            wait_for_archives(c, [aid])
            wait_idle(c)
            p = by_name(c)
            assert p["kartka.jpg"]["status"] == "ANALYZED"  # pierwszy odsiew przepuścił
            c.post("/api/review/keep", json={"ids": [p["czat.png"]["id"]]})  # użytkownik uratował
            wait_idle(c)
            c.post("/api/pipeline/organize")
            kartka_sorted = Path(c.get(f"/api/photos/{p['kartka.jpg']['id']}").json()["sorted_path"])
            assert kartka_sorted.is_file()

            summary = c.get("/api/recheck").json()
            assert summary["eligible"] == 3 and summary["unchecked"] == 3  # czat zachowany ręcznie – pominięty

            # próg 0.99: model jest pewny na 0.95 -> nic nie trafia do kosza
            assert c.put("/api/settings", json={"changes": {"recheck_min_confidence": 0.99}}).json()["restarted"] == []
            assert c.post("/api/recheck/start", json={"only_unchecked": True}).json() == {"queued": 3}
            summary = _wait_recheck(c)
            assert summary["checked"] == 3 and summary["flagged_total"] == 0 and summary["unchecked"] == 0
            assert c.post("/api/recheck/start", json={"only_unchecked": True}).json() == {"queued": 0}

            c.put("/api/settings", json={"changes": {"recheck_min_confidence": 0.75}})
            assert c.post("/api/recheck/start", json={"only_unchecked": False}).json() == {"queued": 3}
            summary = _wait_recheck(c)
            assert summary["flagged_total"] == 1 and summary["flagged_waiting"] == 1 and summary["eligible"] == 2

            kartka = c.get(f"/api/photos/{p['kartka.jpg']['id']}").json()
            assert kartka["status"] == "TRASH_CANDIDATE" and kartka["category"] == "DOCUMENT_NOTE"
            assert kartka["category_reason"].startswith("Drugi przegląd")
            assert "Kosz" in Path(kartka["current_path"]).parts and Path(kartka["current_path"]).is_file()
            assert kartka["sorted_path"] is None and not kartka_sorted.exists()
            assert c.get(f"/api/photos/{p['las.jpg']['id']}").json()["status"] == "ANALYZED"

            review = c.get("/api/review", params={"filter": "RECHECK"}).json()
            assert [x["id"] for x in review["items"]] == [kartka["id"]]
            assert c.get("/api/review/counts").json()["RECHECK"] == 1

            # „Zachowaj” – zdjęcie wraca i więcej nie jest sprawdzane
            c.post("/api/review/keep", json={"ids": [kartka["id"]]})
            wait_idle(c)
            assert c.post("/api/recheck/start", json={"only_unchecked": False}).json() == {"queued": 2}
            assert c.post("/api/recheck/stop").json()["cancelled"] <= 2
