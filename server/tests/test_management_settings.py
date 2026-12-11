from __future__ import annotations

import base64
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.main import create_app
from app.management.auth import hash_password
from app.models import AuditRow, RuntimeSettingsRow
from app.search import BraveSearch, DeepSeekSearch, SearchHit

LOGIN_URL = "/management/api/login"
SESSION_URL = "/management/api/session"
SETTINGS_URL = "/management/api/settings"
TEST_LLM_URL = "/management/api/settings/test-llm"
TEST_SEARCH_URL = "/management/api/settings/test-search"

LLM_API_KEY = "sk-plaintext-secret-value"


def _engine():
    return create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )


def _make_client(monkeypatch, tmp_path, engine=None) -> TestClient:
    monkeypatch.setenv("MANAGEMENT_UI_PASSWORD_HASH", hash_password("pw"))
    monkeypatch.setenv("SESSION_SECRET", "s" * 32)
    monkeypatch.setenv("CONFIG_SECRET", "c" * 32)
    monkeypatch.setenv("LLM_API_KEY", LLM_API_KEY)
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example/v1")
    monkeypatch.setenv("LLM_MODEL", "env-model")
    monkeypatch.setenv("SIGNING_KEY_B64", base64.b64encode(bytes([7]) * 32).decode("ascii"))
    app = create_app(engine=engine or _engine(), admin_token="secret", storage_root=str(tmp_path))
    return TestClient(app)


@pytest.fixture()
def client(monkeypatch, tmp_path) -> TestClient:
    return _make_client(monkeypatch, tmp_path)


def _login(client: TestClient) -> str:
    response = client.post(LOGIN_URL, json={"password": "pw"})
    assert response.status_code == 200
    return client.get(SESSION_URL).json()["csrf_token"]


def test_create_app_seeds_runtime_settings_from_api_env(monkeypatch, tmp_path):
    engine = _engine()
    _make_client(monkeypatch, tmp_path, engine=engine)

    with Session(engine) as db:
        row = db.get(RuntimeSettingsRow, 1)
    assert row is not None
    assert row.version == 0
    assert row.data["llm_model"] == "env-model"
    assert row.data["llm_base_url"] == "https://llm.example/v1"
    assert row.data["llm_api_key"].startswith("enc:")


def test_get_settings_requires_auth(client):
    assert client.get(SETTINGS_URL).status_code == 401


def test_get_settings_masks_llm_api_key(client):
    _login(client)
    response = client.get(SETTINGS_URL)
    assert response.status_code == 200
    body = response.json()
    assert body["version"] == 0
    assert body["settings"]["llm_api_key"]["configured"] is True
    assert "last4" in body["settings"]["llm_api_key"]
    assert LLM_API_KEY not in response.text
    assert "configured" in response.text


def test_get_settings_does_not_advance_version(client):
    _login(client)
    assert client.get(SETTINGS_URL).status_code == 200
    # Reads must not save or bump the version; create_app already seeded row 1.
    assert client.get(SETTINGS_URL).json()["version"] == 0


def test_put_updates_field_and_increments_version(client):
    csrf = _login(client)
    assert client.get(SETTINGS_URL).json()["version"] == 0

    response = client.put(
        SETTINGS_URL,
        json={"llm_model": "gpt-test"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json() == {"version": 1}

    body = client.get(SETTINGS_URL).json()
    assert body["version"] == 1
    assert body["settings"]["llm_model"] == "gpt-test"


def test_put_writes_audit_row(monkeypatch, tmp_path):
    engine = _engine()
    client = _make_client(monkeypatch, tmp_path, engine=engine)
    csrf = _login(client)
    response = client.put(
        SETTINGS_URL,
        json={"llm_model": "gpt-test", "search_provider": "deepseek"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200

    with Session(engine) as db:
        rows = db.query(AuditRow).filter(AuditRow.action == "settings.update").all()
    assert len(rows) == 1
    assert rows[0].actor == "management"
    assert rows[0].detail == {"keys": ["llm_model", "search_provider"]}


def test_put_rejects_non_editable_field(client):
    csrf = _login(client)
    response = client.put(
        SETTINGS_URL,
        json={"database_url": "x"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 400
    assert client.get(SETTINGS_URL).json()["version"] == 0


def test_put_requires_csrf(client):
    _login(client)
    response = client.put(SETTINGS_URL, json={"llm_model": "gpt-test"})
    assert response.status_code == 403


def test_put_accepts_unchanged_secret_sentinel(client):
    csrf = _login(client)
    response = client.put(
        SETTINGS_URL,
        json={"llm_api_key": "__unchanged__"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    body = client.get(SETTINGS_URL).json()
    assert body["settings"]["llm_api_key"]["configured"] is True
    assert LLM_API_KEY not in client.get(SETTINGS_URL).text


def test_test_llm_reports_success(client, monkeypatch):
    csrf = _login(client)
    calls: list[tuple] = []

    class FakeClient:
        def __init__(self, base_url, api_key, model, timeout_s=60):
            calls.append((base_url, api_key, model, timeout_s))

        def complete_json(self, system, user, schema):
            return {}

    monkeypatch.setattr("app.management.router.OpenAiCompatibleClient", FakeClient)

    response = client.post(
        TEST_LLM_URL,
        json={"base_url": "https://x/v1", "api_key": "k", "model": "m"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["error"] is None
    assert isinstance(body["latency_ms"], int)
    assert calls == [("https://x/v1", "k", "m", 60)]


def test_test_llm_uses_saved_values_when_omitted(client, monkeypatch):
    csrf = _login(client)
    calls: list[tuple] = []

    class FakeClient:
        def __init__(self, base_url, api_key, model, timeout_s=60):
            calls.append((base_url, api_key, model, timeout_s))

        def complete_json(self, system, user, schema):
            return {}

    monkeypatch.setattr("app.management.router.OpenAiCompatibleClient", FakeClient)

    response = client.post(TEST_LLM_URL, json={}, headers={"X-CSRF-Token": csrf})
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert calls == [("https://llm.example/v1", LLM_API_KEY, "env-model", 60.0)]


def test_test_llm_reports_failure(client, monkeypatch):
    csrf = _login(client)

    class BrokenClient:
        def __init__(self, base_url, api_key, model, timeout_s=60):
            pass

        def complete_json(self, system, user, schema):
            raise RuntimeError("boom")

    monkeypatch.setattr("app.management.router.OpenAiCompatibleClient", BrokenClient)

    response = client.post(
        TEST_LLM_URL,
        json={"api_key": "k"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert "boom" in body["error"]
    assert "k" not in body["error"]


def test_test_llm_requires_csrf(client):
    _login(client)
    assert client.post(TEST_LLM_URL, json={}).status_code == 403


def test_test_search_counts_hits(client, monkeypatch):
    csrf = _login(client)
    calls: list[tuple] = []

    def fake_search(self, query, limit=10):
        calls.append((query, limit))
        return [
            SearchHit(url="https://a.example/1"),
            SearchHit(url="https://a.example/2"),
        ]

    monkeypatch.setattr(DeepSeekSearch, "search", fake_search)

    response = client.post(
        TEST_SEARCH_URL,
        json={"provider": "deepseek", "api_key": "key"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    body = response.json()
    assert body == {"ok": True, "count": 2, "error": None}
    assert calls == [("winapp-updater", 3)]


def test_test_search_reports_failure(client, monkeypatch):
    csrf = _login(client)

    def broken_search(self, query, limit=10):
        raise RuntimeError("search down")

    monkeypatch.setattr(DeepSeekSearch, "search", broken_search)

    response = client.post(
        TEST_SEARCH_URL,
        json={"provider": "deepseek", "api_key": "key"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["count"] == 0
    assert "search down" in body["error"]


def test_test_search_fake_provider(client, monkeypatch):
    csrf = _login(client)
    monkeypatch.setattr(
        DeepSeekSearch,
        "search",
        lambda self, query, limit=10: (_ for _ in ()).throw(
            AssertionError("deepseek must not be used")
        ),
    )
    response = client.post(
        TEST_SEARCH_URL,
        json={"provider": "fake"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["count"] == 0


def test_test_search_requires_csrf(client):
    _login(client)
    assert client.post(TEST_SEARCH_URL, json={}).status_code == 403


def test_test_search_brave_provider(client, monkeypatch):
    csrf = _login(client)
    calls: list[tuple] = []

    def fake_search(self, query, limit=10):
        calls.append((self.api_key, query, limit))
        return [SearchHit(url="https://a.example/1")]

    monkeypatch.setattr(BraveSearch, "search", fake_search)
    response = client.post(
        TEST_SEARCH_URL,
        json={"provider": "brave", "api_key": "brave-key"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True, "count": 1, "error": None}
    assert calls == [("brave-key", "winapp-updater", 3)]


def test_test_search_auto_uses_deepseek_when_search_key_missing(client, monkeypatch):
    csrf = _login(client)

    def fake_deepseek(self, query, limit=10):
        return [SearchHit(url="https://a.example/1"), SearchHit(url="https://a.example/2")]

    def fail_brave(self, query, limit=10):
        raise AssertionError("brave must not be used without a search key")

    monkeypatch.setattr(DeepSeekSearch, "search", fake_deepseek)
    monkeypatch.setattr(BraveSearch, "search", fail_brave)
    response = client.post(
        TEST_SEARCH_URL,
        json={"provider": "auto"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True, "count": 2, "error": None}


def test_test_search_auto_without_keys_reports_error(client, monkeypatch):
    csrf = _login(client)
    monkeypatch.setattr(
        "app.management.router.load_effective_settings",
        lambda session, env: SimpleNamespace(
            search_provider="auto",
            search_api_key="",
            llm_api_key="",
        ),
    )
    response = client.post(
        TEST_SEARCH_URL,
        json={"provider": "auto"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert "auto search requires" in body["error"]


def test_test_search_unsupported_provider_reports_error(client):
    csrf = _login(client)
    response = client.post(
        TEST_SEARCH_URL,
        json={"provider": "bogus"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert "unsupported search provider" in body["error"]


def test_test_search_unchanged_secret_uses_saved_key(client, monkeypatch):
    csrf = _login(client)
    calls: list[str] = []

    def fake_search(self, query, limit=10):
        calls.append(self.api_key)
        return []

    monkeypatch.setattr(DeepSeekSearch, "search", fake_search)
    response = client.post(
        TEST_SEARCH_URL,
        json={"provider": "deepseek", "api_key": "__unchanged__"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert calls == [LLM_API_KEY]


def test_test_search_redacts_used_key_from_error(client, monkeypatch):
    csrf = _login(client)

    def broken_search(self, query, limit=10):
        raise RuntimeError(f"provider rejected {self.api_key}")

    monkeypatch.setattr(DeepSeekSearch, "search", broken_search)
    response = client.post(
        TEST_SEARCH_URL,
        json={"provider": "deepseek", "api_key": "super-secret-key"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert "super-secret-key" not in body["error"]
    assert "***" in body["error"]


def test_test_search_auto_uses_brave_when_only_search_key_exists(client, monkeypatch):
    csrf = _login(client)
    calls: list[str] = []

    def fake_brave(self, query, limit=10):
        calls.append(self.api_key)
        return [SearchHit(url="https://a.example/1")]

    monkeypatch.setattr(
        "app.management.router.load_effective_settings",
        lambda session, env: SimpleNamespace(
            search_provider="auto",
            search_api_key="brave-key",
            llm_api_key="",
        ),
    )
    monkeypatch.setattr(BraveSearch, "search", fake_brave)
    response = client.post(
        TEST_SEARCH_URL,
        json={"provider": "auto"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True, "count": 1, "error": None}
    assert calls == ["brave-key"]
