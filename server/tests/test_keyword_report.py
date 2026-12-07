from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.db import init_db
from app.keyword_report import KeywordReportLimiter, client_ip
from app.main import create_app
from app.models import KeywordSearchRow


def _client(monkeypatch, tmp_path, **env):
    monkeypatch.setenv(
        "SIGNING_KEY_B64", base64.b64encode(bytes([7]) * 32).decode("ascii")
    )
    monkeypatch.setenv("SIGNING_KEY_ID", "test-2026-11")
    monkeypatch.setenv("KEYWORD_REPORT_RATE_LIMIT", "2")
    monkeypatch.setenv("KEYWORD_REPORT_DAILY_LIMIT", "10")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    init_db(engine)
    app = create_app(engine=engine, admin_token="secret", storage_root=str(tmp_path))
    return TestClient(app), engine


def test_records_and_normalizes_keyword(monkeypatch, tmp_path):
    client, engine = _client(monkeypatch, tmp_path)

    response = client.post("/api/search-keywords", json={"query": "  Foo   Bar  "})
    assert response.status_code == 200
    assert response.json() == {"ok": True}

    with Session(engine) as session:
        row = session.scalar(select(KeywordSearchRow))
        assert row is not None
        assert row.keyword == "Foo   Bar"
        assert row.normalized == "foo bar"
        assert row.count == 1

    again = client.post("/api/search-keywords", json={"query": "foo bar"})
    assert again.status_code == 200
    with Session(engine) as session:
        row = session.scalar(select(KeywordSearchRow))
        assert row.count == 2


@pytest.mark.parametrize("query", ["", "   ", "x" * 101])
def test_rejects_empty_or_too_long_query(monkeypatch, tmp_path, query):
    client, _ = _client(monkeypatch, tmp_path)
    response = client.post("/api/search-keywords", json={"query": query})
    assert response.status_code == 400


def test_rate_limits_per_client_ip(monkeypatch, tmp_path):
    client, _ = _client(monkeypatch, tmp_path)

    for _ in range(2):
        assert client.post("/api/search-keywords", json={"query": "alpha"}).status_code == 200

    limited = client.post("/api/search-keywords", json={"query": "beta"})
    assert limited.status_code == 429

    other = client.post(
        "/api/search-keywords",
        json={"query": "gamma"},
        headers={"X-Real-IP": "5.6.7.8"},
    )
    assert other.status_code == 200


def test_daily_limit_zero_disables_reporting(monkeypatch, tmp_path):
    client, _ = _client(monkeypatch, tmp_path, KEYWORD_REPORT_DAILY_LIMIT="0")
    response = client.post("/api/search-keywords", json={"query": "alpha"})
    assert response.status_code == 503


def test_limiter_caps_distinct_ips():
    limiter = KeywordReportLimiter(max_ips=2)
    for ip in ("a", "b"):
        assert limiter.allow(ip, max_per_hour=10, max_per_day=10, now=0)
        limiter.record(ip, now=0)
    assert not limiter.allow("c", max_per_hour=10, max_per_day=10, now=0)
    assert len(limiter._events) <= 2


def test_client_ip_uses_header_only_behind_private_peer():
    private_scope = {
        "type": "http",
        "headers": [(b"x-real-ip", b"1.2.3.4")],
        "client": ("10.0.0.1", 1),
    }
    public_scope = {
        "type": "http",
        "headers": [(b"x-real-ip", b"1.2.3.4")],
        "client": ("8.8.8.8", 1),
    }
    assert client_ip(Request(private_scope)) == "1.2.3.4"
    assert client_ip(Request(public_scope)) == "8.8.8.8"
