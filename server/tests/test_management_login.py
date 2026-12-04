from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.main import create_app
from app.management.auth import hash_password, sign_session
from app.models import AuditRow

LOGIN_URL = "/management/api/login"
SESSION_URL = "/management/api/session"
LOGOUT_URL = "/management/api/logout"


def _engine():
    return create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )


def _make_client(
    monkeypatch,
    tmp_path,
    *,
    session_secret: str = "s" * 32,
    password_hash: str | None = None,
    engine=None,
) -> TestClient:
    monkeypatch.setenv(
        "MANAGEMENT_UI_PASSWORD_HASH",
        hash_password("pw") if password_hash is None else password_hash,
    )
    monkeypatch.setenv("SESSION_SECRET", session_secret)
    monkeypatch.setenv("CONFIG_SECRET", "c" * 32)
    monkeypatch.setenv(
        "SIGNING_KEY_B64", base64.b64encode(bytes([7]) * 32).decode("ascii")
    )
    app = create_app(
        engine=engine or _engine(), admin_token="secret", storage_root=str(tmp_path)
    )
    return TestClient(app)


@pytest.fixture()
def client(monkeypatch, tmp_path) -> TestClient:
    return _make_client(monkeypatch, tmp_path)


def _login(client: TestClient) -> None:
    response = client.post(LOGIN_URL, json={"password": "pw"})
    assert response.status_code == 200


def test_login_sets_httponly_cookie(client):
    response = client.post(LOGIN_URL, json={"password": "pw"})
    assert response.status_code == 200
    cookie = response.headers.get("set-cookie", "")
    assert "winapp_management=" in cookie
    assert "HttpOnly" in cookie


def test_wrong_password_returns_401(client):
    response = client.post(LOGIN_URL, json={"password": "nope"})
    assert response.status_code == 401


def test_session_requires_cookie(client):
    assert client.get(SESSION_URL).status_code == 401


def test_session_returns_csrf_token(client):
    _login(client)
    response = client.get(SESSION_URL)
    assert response.status_code == 200
    body = response.json()
    assert body["authenticated"] is True
    assert body["csrf_token"]
    assert body["expires_at"]


def test_logout_with_csrf_clears_session(client):
    _login(client)
    csrf = client.get(SESSION_URL).json()["csrf_token"]
    response = client.post(LOGOUT_URL, headers={"X-CSRF-Token": csrf})
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert client.get(SESSION_URL).status_code == 401


def test_logout_without_csrf_returns_403(client):
    _login(client)
    assert client.post(LOGOUT_URL).status_code == 403
    assert client.get(SESSION_URL).status_code == 200


def test_login_with_empty_session_secret_returns_503(monkeypatch, tmp_path):
    client = _make_client(monkeypatch, tmp_path, session_secret="")
    response = client.post(LOGIN_URL, json={"password": "pw"})
    assert response.status_code == 503


def test_login_rate_limited_after_five_failures(client):
    for _ in range(5):
        assert client.post(LOGIN_URL, json={"password": "nope"}).status_code == 401
    assert client.post(LOGIN_URL, json={"password": "nope"}).status_code == 429
    assert client.post(LOGIN_URL, json={"password": "pw"}).status_code == 429


def test_login_success_and_failure_are_audited(monkeypatch, tmp_path):
    engine = _engine()
    client = _make_client(monkeypatch, tmp_path, engine=engine)

    assert client.post(LOGIN_URL, json={"password": "nope"}).status_code == 401
    assert client.post(LOGIN_URL, json={"password": "pw"}).status_code == 200

    with Session(engine) as db:
        rows = db.scalars(select(AuditRow)).all()
    by_action = {row.action: row for row in rows}
    assert by_action["login_failed"].actor == "anonymous"
    assert by_action["login_failed"].detail["reason"] == "bad_password"
    assert by_action["login_failed"].detail["ip"]
    assert by_action["login"].actor == "management"
    assert by_action["login"].detail["ip"]
    # Passwords must never be written to the audit log.
    assert all("nope" not in str(row.detail) for row in rows)


def test_non_ascii_csrf_token_is_rejected(client):
    _login(client)
    # Real servers receive header bytes decoded as Latin-1; httpx only allows
    # ASCII strings, so send the raw non-ASCII byte sequence.
    response = client.post(
        LOGOUT_URL, headers={"X-CSRF-Token": "é".encode("latin-1")}
    )
    assert response.status_code == 403
    assert client.get(SESSION_URL).status_code == 200


def test_session_rejected_when_password_hash_is_empty(monkeypatch, tmp_path):
    client = _make_client(monkeypatch, tmp_path, password_hash="")
    token = sign_session({"sub": "management", "csrf": "csrf"}, "s" * 32)
    client.cookies.set("winapp_management", token, path="/management")

    assert client.get(SESSION_URL).status_code == 401
