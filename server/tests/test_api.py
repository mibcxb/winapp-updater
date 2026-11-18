import base64

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import init_db
from app.main import create_app
from app.models import AppRow


def _demo_engine():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    init_db(engine)
    with Session(engine) as s:
        s.add(
            AppRow(
                key="demo/app",
                display_name="Demo",
                aliases=[],
                publisher_names=["Demo Inc."],
                product_names=["Demo"],
                exe_names=[],
                official_hosts=["demo.com"],
                official_site="https://demo.com/",
                download_page="https://demo.com/",
                status="active",
                tier="normal",
                fail_streak=0,
            )
        )
        s.commit()
    return engine


@pytest.fixture()
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("SIGNING_KEY_B64", base64.b64encode(bytes([7]) * 32).decode("ascii"))
    monkeypatch.setenv("SIGNING_KEY_ID", "test-2026-11")
    app = create_app(engine=_demo_engine(), admin_token="secret", storage_root=str(tmp_path))
    return TestClient(app)


def test_requires_token(client):
    assert client.get("/api/apps").status_code == 401


def test_lists_apps(client):
    resp = client.get("/api/apps", headers={"X-Admin-Token": "secret"})
    assert resp.status_code == 200
    assert resp.json()["items"][0]["key"] == "demo/app"


def test_refresh_enqueues_job(client):
    resp = client.post("/api/apps/demo/app/refresh", headers={"X-Admin-Token": "secret"})
    assert resp.status_code == 200
    assert resp.json()["job_id"]


def test_override_roundtrip(client):
    h = {"X-Admin-Token": "secret"}
    resp = client.put(
        "/api/apps/demo/app/override",
        headers=h,
        json={"patch": {"status": "landing"}, "note": "manual"},
    )
    assert resp.status_code == 200
    detail = client.get("/api/apps/demo/app", headers=h).json()
    assert detail["override"]["note"] == "manual"
    assert detail["history"] == []
    assert client.delete("/api/apps/demo/app/override", headers=h).status_code == 200


def test_publish_endpoint_writes_signed_catalog(client, tmp_path):
    resp = client.post("/api/publish", headers={"X-Admin-Token": "secret"})
    assert resp.status_code == 200
    assert (tmp_path / "current" / "index.json").exists()
    assert resp.json()["catalog_version"]


def test_job_evidence_endpoint(client):
    h = {"X-Admin-Token": "secret"}
    job_id = client.post("/api/apps/demo/app/refresh", headers=h).json()["job_id"]
    resp = client.get(f"/api/jobs/{job_id}/evidence", headers=h)
    assert resp.status_code == 200
    assert resp.json()["items"] == []


def test_empty_admin_token_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setenv("ADMIN_TOKEN", "")
    app = create_app(engine=_demo_engine(), admin_token="", storage_root=str(tmp_path))
    client = TestClient(app)
    assert client.get("/api/apps").status_code == 401
    assert client.get("/api/apps", headers={"X-Admin-Token": ""}).status_code == 401


def test_invalid_signing_key_returns_400(monkeypatch, tmp_path):
    monkeypatch.setenv("SIGNING_KEY_B64", "not-base64")
    app = create_app(engine=_demo_engine(), admin_token="secret", storage_root=str(tmp_path))
    client = TestClient(app)
    resp = client.post("/api/publish", headers={"X-Admin-Token": "secret"})
    assert resp.status_code == 400
