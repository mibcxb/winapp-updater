from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import init_db
from app.main import create_app
from app.runtime_settings import save_runtime_settings

CONFIG_SECRET = "task-11-test-config-secret"


def _in_memory_engine():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    init_db(engine)
    return engine


@pytest.fixture()
def app_env(monkeypatch, tmp_path):
    monkeypatch.setenv("SIGNING_KEY_B64", base64.b64encode(bytes([7]) * 32).decode("ascii"))
    monkeypatch.setenv("SIGNING_KEY_ID", "test-2026-11")
    monkeypatch.setenv("CONFIG_SECRET", CONFIG_SECRET)
    # Env defaults stay permissive on purpose: only the runtime override may
    # change the effective limits, so these tests fail against env-only reads.
    monkeypatch.setenv("SITE_REQUEST_RATE_LIMIT", "100")
    monkeypatch.setenv("SITE_REQUEST_MAX_PENDING", "1000")
    monkeypatch.setattr("app.api.validate_url", lambda url, hosts: url)
    engine = _in_memory_engine()
    app = create_app(engine=engine, admin_token="secret", storage_root=str(tmp_path))
    return engine, app


def _save_runtime(engine, patch):
    env = Settings.from_env()
    with Session(engine) as session:
        save_runtime_settings(session, patch, updated_by="test", env=env)


def test_runtime_rate_limit_blocks_second_submission(app_env):
    engine, app = app_env
    _save_runtime(engine, {"site_request_rate_limit": 1, "site_request_max_pending": 1000})
    client = TestClient(app)

    first = client.post(
        "/api/site-requests",
        json={"display_name": "New App", "url": "https://new.example/"},
    )
    second = client.post(
        "/api/site-requests",
        json={"display_name": "Other App", "url": "https://other.example/"},
    )

    assert first.status_code == 202
    assert second.status_code == 429


def test_runtime_max_pending_zero_returns_503(app_env):
    engine, app = app_env
    _save_runtime(engine, {"site_request_rate_limit": 100, "site_request_max_pending": 0})
    client = TestClient(app)

    resp = client.post(
        "/api/site-requests",
        json={"display_name": "New App", "url": "https://new.example/"},
    )

    assert resp.status_code == 503


def test_defaults_accept_submission_without_runtime_overrides(app_env):
    _engine, app = app_env
    client = TestClient(app)

    resp = client.post(
        "/api/site-requests",
        json={"display_name": "New App", "url": "https://new.example/"},
    )

    assert resp.status_code == 202
    assert resp.json()["status"] == "pending"
