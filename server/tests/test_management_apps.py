from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.main import create_app
from app.management.auth import hash_password
from app.models import (
    AppRow,
    AuditRow,
    JobRow,
    OverrideRow,
    PublishRunRow,
    ReleaseRow,
    utcnow,
)

LOGIN_URL = "/management/api/login"
SESSION_URL = "/management/api/session"
DASHBOARD_URL = "/management/api/dashboard"
APPS_URL = "/management/api/apps"


def _engine():
    return create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )


def _make_client(monkeypatch, tmp_path) -> tuple[TestClient, object]:
    monkeypatch.setenv("MANAGEMENT_UI_PASSWORD_HASH", hash_password("pw"))
    monkeypatch.setenv("SESSION_SECRET", "s" * 32)
    monkeypatch.setenv("CONFIG_SECRET", "c" * 32)
    monkeypatch.setenv("SIGNING_KEY_B64", base64.b64encode(bytes([7]) * 32).decode("ascii"))
    monkeypatch.setenv("EVIDENCE_DIR", str(tmp_path / "evidence"))
    engine = _engine()
    app = create_app(engine=engine, admin_token="secret", storage_root=str(tmp_path))
    return TestClient(app), engine


@pytest.fixture()
def managed(monkeypatch, tmp_path):
    return _make_client(monkeypatch, tmp_path)


def _login(client: TestClient) -> str:
    response = client.post(LOGIN_URL, json={"password": "pw"})
    assert response.status_code == 200
    return client.get(SESSION_URL).json()["csrf_token"]


def _app(key: str, *, status: str = "active", tier: str = "normal", **kwargs) -> AppRow:
    return AppRow(
        key=key,
        display_name=kwargs.pop("display_name", key.title()),
        aliases=kwargs.pop("aliases", []),
        publisher_names=[],
        product_names=[],
        exe_names=[],
        official_site=kwargs.pop("official_site", f"https://{key}.example.com"),
        official_hosts=kwargs.pop("official_hosts", [f"{key}.example.com"]),
        download_page=None,
        status=status,
        tier=tier,
        next_run_at=utcnow(),
        fail_streak=kwargs.pop("fail_streak", 0),
    )


def test_dashboard_returns_summary(managed, tmp_path):
    client, engine = managed
    (tmp_path / "releases" / "20261204T000000Z").mkdir(parents=True)
    (tmp_path / "releases" / "20261204T000000Z" / "index.json").write_text("{}")
    (tmp_path / "current").mkdir()
    (tmp_path / "current" / "index.json").write_text("{}")
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    (evidence / "note.txt").write_text("abcd")

    with Session(engine) as db:
        db.add_all(
            [
                _app("a"),
                _app("b"),
                _app("c", status="landing"),
                _app("d", status="stale"),
                _app("e", status="unresolved"),
            ]
        )
        db.add_all(
            [
                JobRow(type="refresh_app", key="a", status="queued"),
                JobRow(type="refresh_app", key="b", status="running", locked_by="worker"),
                JobRow(type="refresh_app", key="c", status="failed"),
                JobRow(type="refresh_app", key="d", status="done"),
            ]
        )
        db.add(
            PublishRunRow(
                catalog_version="20261204T000000Z",
                stats={"apps": 3, "updatable": 2},
                key_id="dev",
            )
        )
        db.commit()

    _login(client)
    response = client.get(DASHBOARD_URL)
    assert response.status_code == 200
    body = response.json()
    assert body["apps_total"] == 5
    assert body["by_status"] == {
        "active": 2,
        "landing": 1,
        "stale": 1,
        "unresolved": 1,
    }
    assert body["jobs"] == {"queued": 1, "running": 1, "failed": 1}
    assert body["last_publish"]["version"] == "20261204T000000Z"
    assert body["last_publish"]["stats"] == {"apps": 3, "updatable": 2}
    assert body["last_publish"]["created_at"]
    assert body["storage"]["releases"] == {"bytes": 2, "files": 1}
    assert body["storage"]["current"] == {"bytes": 2, "files": 1}
    assert body["storage"]["evidence"] == {"bytes": 4, "files": 1}
    assert body["settings_version"] == 0


def test_dashboard_requires_session(managed):
    client, _ = managed
    assert client.get(DASHBOARD_URL).status_code == 401


def test_apps_list_filters_and_paginates(managed):
    client, engine = managed
    with Session(engine) as db:
        db.add_all(
            [
                _app("alpha", display_name="Alpha Tool"),
                _app("beta", display_name="Beta Tool", status="landing"),
                _app("gamma", display_name="Gamma Thing"),
            ]
        )
        db.commit()

    _login(client)

    body = client.get(APPS_URL, params={"q": "alpha"}).json()
    assert body["total"] == 1
    assert [row["key"] for row in body["items"]] == ["alpha"]

    body = client.get(APPS_URL, params={"status": "landing"}).json()
    assert body["total"] == 1
    assert [row["key"] for row in body["items"]] == ["beta"]

    body = client.get(APPS_URL, params={"page": 2, "size": 2}).json()
    assert body["total"] == 3
    assert [row["key"] for row in body["items"]] == ["gamma"]

    item = body["items"][0]
    assert {"key", "display_name", "status", "official_site", "updated_at"} <= set(item)
    assert "last_run_at" in item
    assert "fail_streak" in item


def test_app_detail_includes_override_and_history(managed):
    client, engine = managed
    with Session(engine) as db:
        db.add(_app("alpha"))
        db.add(OverrideRow(key="alpha", patch={"status": "stale"}, note="manual"))
        db.add_all(
            [
                ReleaseRow(
                    key="alpha",
                    version="1.0",
                    download={"type": "direct"},
                    source_url="https://alpha.example.com/1",
                    consecutive_hits=1,
                    verified_at=utcnow(),
                    published=True,
                ),
                ReleaseRow(
                    key="alpha",
                    version="2.0",
                    download={"type": "direct"},
                    source_url="https://alpha.example.com/2",
                    consecutive_hits=2,
                    verified_at=utcnow(),
                    published=False,
                ),
            ]
        )
        db.commit()

    _login(client)
    response = client.get(f"{APPS_URL}/alpha")
    assert response.status_code == 200
    body = response.json()
    assert body["key"] == "alpha"
    assert body["override"] == {"patch": {"status": "stale"}, "note": "manual"}
    assert [row["version"] for row in body["history"]] == ["2.0", "1.0"]
    assert body["history"][0]["consecutive_hits"] == 2
    assert body["history"][0]["published"] is False


def test_create_app_uses_registrable_host_and_landing_status(managed):
    client, engine = managed
    csrf = _login(client)

    response = client.post(
        APPS_URL,
        json={
            "key": "chrome",
            "display_name": "Google Chrome",
            "official_site": "https://www.google.com/chrome/",
            "download_page": "https://www.google.com/chrome/download",
            "aliases": ["Chrome"],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["key"] == "chrome"
    assert body["official_hosts"] == ["google.com"]
    assert body["status"] == "landing"
    assert body["tier"] == "normal"

    with Session(engine) as db:
        app = db.get(AppRow, "chrome")
        assert app is not None
        assert app.official_hosts == ["google.com"]
        assert app.status == "landing"
        assert app.next_run_at is not None
        actions = [row.action for row in db.query(AuditRow).all()]
    assert "app.create" in actions

    duplicate = client.post(
        APPS_URL,
        json={
            "key": "chrome",
            "display_name": "Again",
            "official_site": "https://www.google.com/",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert duplicate.status_code == 409


@pytest.mark.parametrize(
    "key",
    [
        "../x",
        "Foo",
        "a//b",
        "a\x01b",
        "/demo",
        "demo/",
        "a..b",
        "demo\\app",
    ],
)
def test_create_app_rejects_invalid_keys(managed, key):
    client, _ = managed
    csrf = _login(client)

    response = client.post(
        APPS_URL,
        json={
            "key": key,
            "display_name": "Demo",
            "official_site": "https://demo.example.com/",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 400


def test_create_app_accepts_slash_separated_slug_key(managed):
    client, engine = managed
    csrf = _login(client)

    response = client.post(
        APPS_URL,
        json={
            "key": "demo/app",
            "display_name": "Demo App",
            "official_site": "https://demo.example.com/",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json()["key"] == "demo/app"

    with Session(engine) as db:
        assert db.get(AppRow, "demo/app") is not None


@pytest.mark.parametrize(
    "site",
    [
        "https://co.uk/",
        "https://com/",
        "https://192.168.1.1/",
        "https://localhost/",
    ],
)
def test_create_app_rejects_non_registrable_official_site(managed, site):
    client, _ = managed
    csrf = _login(client)

    response = client.post(
        APPS_URL,
        json={
            "key": "site-test",
            "display_name": "Site Test",
            "official_site": site,
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 400


def test_create_app_accepts_registrable_official_site(managed):
    client, _ = managed
    csrf = _login(client)

    response = client.post(
        APPS_URL,
        json={
            "key": "site-test",
            "display_name": "Site Test",
            "official_site": "https://demo.example.com/",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json()["official_hosts"] == ["example.com"]


@pytest.mark.parametrize(
    "payload",
    [
        {
            "key": "too-long-name",
            "display_name": "x" * 301,
            "official_site": "https://demo.example.com/",
        },
        {
            "key": "too-long-site",
            "display_name": "Demo",
            "official_site": "https://demo.example.com/" + "x" * 500,
        },
        {
            "key": "too-long-download",
            "display_name": "Demo",
            "official_site": "https://demo.example.com/",
            "download_page": "https://demo.example.com/" + "x" * 500,
        },
    ],
)
def test_create_app_rejects_overlong_fields_with_400(managed, payload):
    client, _ = managed
    csrf = _login(client)

    response = client.post(APPS_URL, json=payload, headers={"X-CSRF-Token": csrf})
    assert response.status_code == 400


def test_patch_tier_is_direct_and_status_goes_to_override(managed):
    client, engine = managed
    csrf = _login(client)
    with Session(engine) as db:
        db.add(_app("alpha"))
        db.add(OverrideRow(key="alpha", patch={"display_name": "Keep"}, note="old"))
        db.commit()

    response = client.patch(
        f"{APPS_URL}/alpha",
        json={"tier": "priority"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json()["tier"] == "priority"

    response = client.patch(
        f"{APPS_URL}/alpha",
        json={"status": "stale"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200

    with Session(engine) as db:
        app = db.get(AppRow, "alpha")
        assert app.tier == "priority"
        override = db.get(OverrideRow, "alpha")
        assert override.patch == {"display_name": "Keep", "status": "stale"}
        assert override.note == "old"
        actions = [row.action for row in db.query(AuditRow).all()]
    assert "app.update" in actions


def test_override_put_requires_note_and_delete_clears_it(managed):
    client, engine = managed
    csrf = _login(client)
    with Session(engine) as db:
        db.add(_app("alpha"))
        db.commit()

    missing = client.put(
        f"{APPS_URL}/alpha/override",
        json={"patch": {"status": "stale"}},
        headers={"X-CSRF-Token": csrf},
    )
    assert missing.status_code == 400

    response = client.put(
        f"{APPS_URL}/alpha/override",
        json={"patch": {"status": "stale"}, "note": "manual review"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    detail = client.get(f"{APPS_URL}/alpha").json()
    assert detail["override"] == {"patch": {"status": "stale"}, "note": "manual review"}

    response = client.delete(f"{APPS_URL}/alpha/override", headers={"X-CSRF-Token": csrf})
    assert response.status_code == 200
    assert client.get(f"{APPS_URL}/alpha").json()["override"] is None

    with Session(engine) as db:
        actions = [row.action for row in db.query(AuditRow).all()]
    assert "override.put" in actions
    assert "override.delete" in actions


def test_refresh_and_hash_conflict_on_duplicate_enqueue(managed):
    client, engine = managed
    csrf = _login(client)
    with Session(engine) as db:
        db.add(_app("alpha"))
        db.add(
            ReleaseRow(
                key="alpha",
                version="1.0",
                download={"type": "direct", "url": "https://alpha.example.com/a.exe"},
                source_url="https://alpha.example.com/1",
                verified_at=utcnow(),
                published=True,
            )
        )
        db.commit()

    first = client.post(f"{APPS_URL}/alpha/refresh", headers={"X-CSRF-Token": csrf})
    assert first.status_code == 200
    assert first.json()["job_id"] > 0
    second = client.post(f"{APPS_URL}/alpha/refresh", headers={"X-CSRF-Token": csrf})
    assert second.status_code == 409

    first = client.post(f"{APPS_URL}/alpha/hash", headers={"X-CSRF-Token": csrf})
    assert first.status_code == 200
    second = client.post(f"{APPS_URL}/alpha/hash", headers={"X-CSRF-Token": csrf})
    assert second.status_code == 409

    with Session(engine) as db:
        actions = [row.action for row in db.query(AuditRow).all()]
    # Rejected duplicate enqueues must not be audited.
    assert actions.count("app.refresh") == 1
    assert actions.count("app.hash") == 1


def test_refresh_and_hash_return_404_for_missing_app(managed):
    client, _ = managed
    csrf = _login(client)
    assert (
        client.post(f"{APPS_URL}/nope/refresh", headers={"X-CSRF-Token": csrf})
    ).status_code == 404
    assert (client.post(f"{APPS_URL}/nope/hash", headers={"X-CSRF-Token": csrf})).status_code == 404


def test_batch_refresh_counts_enqueued_jobs(managed):
    client, engine = managed
    csrf = _login(client)
    with Session(engine) as db:
        db.add_all([_app("alpha"), _app("beta"), _app("gamma")])
        db.commit()

    response = client.post(
        f"{APPS_URL}/batch",
        json={"keys": ["alpha", "beta"], "action": "refresh"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json() == {"updated": 2}

    response = client.post(
        f"{APPS_URL}/batch",
        json={"keys": ["alpha", "beta"], "action": "refresh"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.json() == {"updated": 0}

    with Session(engine) as db:
        audits = db.query(AuditRow).filter(AuditRow.action == "app.batch").all()
    assert len(audits) == 2
    assert audits[0].detail == {
        "action": "refresh",
        "keys": ["alpha", "beta"],
        "updated": 2,
    }


def test_apps_list_rejects_invalid_pagination(managed):
    client, _ = managed
    _login(client)

    assert client.get(APPS_URL, params={"page": 0}).status_code == 422
    assert client.get(APPS_URL, params={"size": 0}).status_code == 422
    assert client.get(APPS_URL, params={"size": 201}).status_code == 422


FILTER_URL = "/management/api/filter-list"


def test_management_filter_list_roundtrip(managed):
    client, engine = managed
    csrf = _login(client)

    response = client.get(FILTER_URL)
    assert response.status_code == 200
    assert response.json()["version"] == 0
    assert "notepad.exe" in response.json()["exe_names"]

    updated = client.put(
        FILTER_URL,
        json={
            "path_prefixes": ["c:\\tools\\"],
            "exe_names": ["custom.exe"],
            "name_patterns": ["Custom *"],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert updated.status_code == 200
    assert updated.json()["version"] == 1
    assert client.get(FILTER_URL).json()["exe_names"] == ["custom.exe"]

    with Session(engine) as db:
        audits = db.query(AuditRow).filter(AuditRow.action == "filter_list.update").all()
    assert len(audits) == 1
    assert audits[0].detail == {"version": 1}


def test_management_filter_list_rejects_invalid_body(managed):
    client, _ = managed
    csrf = _login(client)
    response = client.put(
        FILTER_URL,
        json={"unknown": []},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 400


def test_probe_version_enqueues_and_conflicts(managed):
    client, engine = managed
    csrf = _login(client)
    with Session(engine) as db:
        db.add(_app("alpha"))
        db.commit()

    first = client.post(f"{APPS_URL}/alpha/probe", headers={"X-CSRF-Token": csrf})
    assert first.status_code == 200
    assert first.json()["job_id"] > 0
    second = client.post(f"{APPS_URL}/alpha/probe", headers={"X-CSRF-Token": csrf})
    assert second.status_code == 409
    missing = client.post(f"{APPS_URL}/nope/probe", headers={"X-CSRF-Token": csrf})
    assert missing.status_code == 404

    with Session(engine) as db:
        actions = [row.action for row in db.query(AuditRow).all()]
    assert actions.count("app.probe") == 1


def test_batch_status_and_tier_updates(managed):
    client, engine = managed
    csrf = _login(client)
    with Session(engine) as db:
        db.add_all([_app("alpha"), _app("beta")])
        db.commit()

    status = client.post(
        f"{APPS_URL}/batch",
        json={"keys": ["alpha", "beta", "missing"], "action": "status", "status": "stale"},
        headers={"X-CSRF-Token": csrf},
    )
    assert status.status_code == 200
    assert status.json() == {"updated": 2}

    tier = client.post(
        f"{APPS_URL}/batch",
        json={"keys": ["alpha", "missing"], "action": "tier", "tier": "priority"},
        headers={"X-CSRF-Token": csrf},
    )
    assert tier.status_code == 200
    assert tier.json() == {"updated": 1}

    with Session(engine) as db:
        assert db.get(AppRow, "alpha").tier == "priority"
        assert db.get(OverrideRow, "alpha").patch["status"] == "stale"


@pytest.mark.parametrize(
    "body",
    [
        {"keys": ["alpha"], "action": "status", "status": "bogus"},
        {"keys": ["alpha"], "action": "tier", "tier": " "},
        {"keys": ["alpha"], "action": "unknown"},
    ],
)
def test_batch_rejects_invalid_actions(managed, body):
    client, engine = managed
    csrf = _login(client)
    with Session(engine) as db:
        db.add(_app("alpha"))
        db.commit()
    response = client.post(f"{APPS_URL}/batch", json=body, headers={"X-CSRF-Token": csrf})
    assert response.status_code == 400


def test_get_app_and_patch_missing_app_return_404(managed):
    client, _ = managed
    csrf = _login(client)
    assert client.get(f"{APPS_URL}/nope").status_code == 404
    assert (
        client.patch(
            f"{APPS_URL}/nope",
            json={"tier": "priority"},
            headers={"X-CSRF-Token": csrf},
        ).status_code
        == 404
    )


def test_patch_rejects_invalid_status(managed):
    client, engine = managed
    csrf = _login(client)
    with Session(engine) as db:
        db.add(_app("alpha"))
        db.commit()
    response = client.patch(
        f"{APPS_URL}/alpha",
        json={"status": "bogus"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 400


def test_hash_rejects_missing_or_non_direct_release(managed):
    client, engine = managed
    csrf = _login(client)
    with Session(engine) as db:
        db.add(_app("alpha"))
        db.commit()
    assert client.post(f"{APPS_URL}/alpha/hash", headers={"X-CSRF-Token": csrf}).status_code == 409

    with Session(engine) as db:
        db.add(
            ReleaseRow(
                key="alpha",
                version="1.0",
                download={"type": "landing", "url": "https://alpha.example.com/"},
                source_url="https://alpha.example.com/",
                verified_at=utcnow(),
                published=True,
            )
        )
        db.commit()
    assert client.post(f"{APPS_URL}/alpha/hash", headers={"X-CSRF-Token": csrf}).status_code == 409


def test_dashboard_without_publish_reports_empty_state(managed):
    client, _ = managed
    _login(client)
    body = client.get(DASHBOARD_URL).json()
    assert body["apps_total"] == 0
    assert body["last_publish"] is None
    assert body["jobs"] == {"queued": 0, "running": 0, "failed": 0}
    assert client.get("/management/api/publish/runs").json() == {"items": []}


def test_mutation_rejects_wrong_csrf_token(managed):
    client, engine = managed
    _login(client)
    with Session(engine) as db:
        db.add(_app("alpha"))
        db.commit()
    response = client.post(f"{APPS_URL}/alpha/refresh", headers={"X-CSRF-Token": "wrong"})
    assert response.status_code == 403
    assert response.json()["detail"] == "invalid csrf token"


def test_put_override_missing_app_returns_404(managed):
    client, _ = managed
    csrf = _login(client)
    response = client.put(
        f"{APPS_URL}/nope/override",
        json={"patch": {"status": "stale"}, "note": "manual"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 404
