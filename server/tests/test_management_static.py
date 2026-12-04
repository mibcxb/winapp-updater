from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from app.main import create_app


def _engine():
    return create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )


def _client(monkeypatch, tmp_path, management_dist: Path) -> TestClient:
    # Keep the management API disabled so /management/api/session is unauthenticated.
    for name in (
        "MANAGEMENT_UI_PASSWORD_HASH",
        "SESSION_SECRET",
        "CONFIG_SECRET",
        "ADMIN_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)
    app = create_app(
        engine=_engine(),
        admin_token="secret",
        storage_root=str(tmp_path),
        management_dist=management_dist,
    )
    return TestClient(app)


def _make_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text(
        "<!doctype html><html><head><title>management</title></head></html>",
        encoding="utf-8",
    )
    return dist


def test_unknown_path_returns_index_html(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path, _make_dist(tmp_path))

    response = client.get("/management/anything")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "<title>management</title>" in response.text


def test_management_api_is_not_shadowed_by_spa(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path, _make_dist(tmp_path))

    response = client.get("/management/api/session")

    assert response.status_code == 401
    assert "text/html" not in response.headers["content-type"]
    assert response.json()["detail"] == "not authenticated"


def test_missing_dist_skips_mount(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path, tmp_path / "missing")

    response = client.get("/management/anything")

    assert response.status_code == 404
    assert "text/html" not in response.headers["content-type"]


def test_management_responses_have_security_headers(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path, _make_dist(tmp_path))

    page = client.get("/management/")
    assert page.status_code == 200
    assert page.headers["x-frame-options"] == "DENY"
    assert page.headers["referrer-policy"] == "no-referrer"
    assert page.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]

    api = client.get("/management/api/session")
    assert api.status_code == 401
    assert api.headers["cache-control"] == "no-store"
    assert api.headers["x-frame-options"] == "DENY"


def test_public_api_does_not_get_management_headers(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path, _make_dist(tmp_path))

    response = client.get("/api/apps")

    assert response.status_code == 401
    assert "content-security-policy" not in response.headers
    assert "x-frame-options" not in response.headers
    assert response.headers.get("cache-control") != "no-store"
