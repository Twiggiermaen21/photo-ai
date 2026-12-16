from __future__ import annotations

from dataclasses import replace

from sqlalchemy import inspect

from app.db import create_db_engine, init_db

from .conftest import TEST_TOKEN, make_client


def test_endpoints_require_token(settings):
    with make_client(settings, token=None) as c:
        assert c.get("/api/health").status_code == 200  # healthcheck jest publiczny
        for method, url in [
            ("GET", "/api/stats"),
            ("GET", "/api/archives"),
            ("GET", "/api/photos"),
            ("POST", "/api/archives"),
            ("POST", "/api/archives/1/retry"),
        ]:
            r = c.request(method, url, json={"paths": ["C:/x.zip"]})
            assert r.status_code == 401, (method, url)
        assert c.get("/api/stats", headers={"X-API-Token": "zly"}).status_code == 401
        assert c.get("/api/stats", headers={"X-API-Token": TEST_TOKEN}).status_code == 200


def test_cross_origin_preflight_is_not_allowed(client):
    """Bez CORS przeglądarka nie wyśle z obcej strony żądania z nagłówkiem X-API-Token."""
    r = client.options(
        "/api/archives",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-api-token,content-type",
        },
    )
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}


def test_token_generated_once_and_persisted(settings):
    auto = replace(settings, api_token=None)
    with make_client(auto, token=None) as c:
        token = c.app.state.api_token
        assert len(token) >= 32
        assert auto.api_token_file.read_text(encoding="utf-8") == token
        assert c.get("/api/stats", headers={"X-API-Token": token}).status_code == 200
    with make_client(auto, token=token) as c:  # restart: ten sam token z pliku
        assert c.app.state.api_token == token
        assert c.get("/api/stats").status_code == 200


def test_old_database_gets_missing_column(settings):
    settings.ensure_dirs()
    engine = create_db_engine(settings.database_url)
    init_db(engine)
    with engine.begin() as conn:  # symulacja bazy z Etapu 1
        conn.exec_driver_sql("INSERT INTO archives (path, status, files_total, files_processed, files_skipped, created_at) "
                             "VALUES ('C:/old.zip', 'DONE', 1, 1, 2, '2026-01-01 00:00:00')")
        conn.exec_driver_sql("ALTER TABLE archives DROP COLUMN skipped_extensions")
    assert "skipped_extensions" not in {c["name"] for c in inspect(engine).get_columns("archives")}
    engine.dispose()

    with make_client(settings) as c:
        archive = c.get("/api/archives").json()[0]
        assert archive["skipped_extensions"] == {}
        assert c.get("/api/stats").json()["skipped_extensions"] == {}
