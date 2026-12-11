from __future__ import annotations

import base64
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.extract import Candidate
from app.main import create_app
from app.management.auth import hash_password
from app.models import (
    AppRow,
    AuditRow,
    EvidenceRow,
    JobRow,
    RuntimeSettingsRow,
    utcnow,
)
from app.publish import LocalStorage
from app.releases import upsert_release

LOGIN_URL = "/management/api/login"
SESSION_URL = "/management/api/session"
PUBLISH_URL = "/management/api/publish"
PUBLISH_RUNS_URL = "/management/api/publish/runs"
PURGE_EVIDENCE_URL = "/management/api/maintenance/purge-evidence"
PRUNE_RELEASES_URL = "/management/api/maintenance/prune-releases"
PURGE_JOBS_URL = "/management/api/maintenance/purge-jobs"
PURGE_AUDIT_URL = "/management/api/maintenance/purge-audit"
STORAGE_URL = "/management/api/maintenance/storage"
AUDIT_URL = "/management/api/audit"

VERSION_RE = re.compile(r"^\d{8}T\d{6}Z$")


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


def _headers(csrf: str) -> dict[str, str]:
    return {"X-CSRF-Token": csrf}


def _app(key: str = "demo/app") -> AppRow:
    return AppRow(
        key=key,
        display_name="Demo",
        aliases=[],
        publisher_names=["Demo Inc."],
        product_names=["Demo"],
        exe_names=["demo.exe"],
        official_site="https://demo.com/",
        official_hosts=["demo.com"],
        download_page="https://demo.com/download",
        status="active",
        tier="normal",
        next_run_at=utcnow(),
        fail_streak=0,
    )


def _published_release(session: Session, key: str = "demo/app") -> None:
    session.add(_app(key))
    session.commit()
    release = upsert_release(
        session,
        key,
        Candidate(
            version="2.0",
            release_date=None,
            download_url="https://demo.com/a.exe",
            arch="x64",
            kind="exe",
            size=100,
            confidence=0.9,
            source_url="https://demo.com/download",
            evidence_quote="2.0",
        ),
    )
    release.consecutive_hits = 2
    release.published = True
    session.commit()


def _evidence_file(tmp_path, name: str, data: bytes = b"evidence"):
    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    path = evidence_dir / name
    path.write_bytes(data)
    return path


def test_local_storage_prune_keeps_newest_and_current(tmp_path):
    storage = LocalStorage(tmp_path, keep=5)
    for i in range(4):
        storage.publish({"index.json": b"{}"}, f"v{i}")

    assert storage.prune(keep=2) == 2
    assert storage.list_releases() == ["v2", "v3"]
    assert (tmp_path / "current").exists()


def test_purge_evidence_all_removes_rows_and_files(managed, tmp_path):
    client, engine = managed
    old_file = _evidence_file(tmp_path, "old.png")
    new_file = _evidence_file(tmp_path, "new.png")
    with Session(engine) as db:
        job = JobRow(type="refresh_app", key="demo/app", status="done")
        db.add(job)
        db.commit()
        db.add_all(
            [
                EvidenceRow(
                    job_id=job.id,
                    key="demo/app",
                    kind="html",
                    url="https://demo.com/old",
                    sha256="a" * 64,
                    path=str(old_file),
                    created_at=utcnow() - timedelta(days=40),
                ),
                EvidenceRow(
                    job_id=job.id,
                    key="demo/app",
                    kind="html",
                    url="https://demo.com/new",
                    sha256="b" * 64,
                    path=str(new_file),
                    created_at=utcnow(),
                ),
            ]
        )
        db.commit()

    csrf = _login(client)
    response = client.post(PURGE_EVIDENCE_URL, json={"all": True}, headers=_headers(csrf))
    assert response.status_code == 200
    assert response.json() == {"removed": 2}
    assert not old_file.exists()
    assert not new_file.exists()

    with Session(engine) as db:
        assert db.scalars(select(EvidenceRow)).all() == []
        audit = db.scalars(
            select(AuditRow).where(AuditRow.action == "maintenance.purge_evidence")
        ).one()
        assert audit.actor == "management"
        assert audit.detail["removed"] == 2


def test_purge_evidence_older_than_days_only_removes_expired(managed, tmp_path):
    client, engine = managed
    old_file = _evidence_file(tmp_path, "expired.png")
    new_file = _evidence_file(tmp_path, "fresh.png")
    with Session(engine) as db:
        job = JobRow(type="refresh_app", key="demo/app", status="done")
        db.add(job)
        db.commit()
        db.add_all(
            [
                EvidenceRow(
                    job_id=job.id,
                    key="demo/app",
                    kind="html",
                    url="https://demo.com/old",
                    sha256="a" * 64,
                    path=str(old_file),
                    created_at=utcnow() - timedelta(days=45),
                ),
                EvidenceRow(
                    job_id=job.id,
                    key="demo/app",
                    kind="html",
                    url="https://demo.com/new",
                    sha256="b" * 64,
                    path=str(new_file),
                    created_at=utcnow(),
                ),
            ]
        )
        db.commit()

    csrf = _login(client)
    response = client.post(
        PURGE_EVIDENCE_URL,
        json={"older_than_days": 30},
        headers=_headers(csrf),
    )
    assert response.status_code == 200
    assert response.json() == {"removed": 1}
    assert not old_file.exists()
    assert new_file.exists()

    with Session(engine) as db:
        assert len(db.scalars(select(EvidenceRow)).all()) == 1


def test_purge_evidence_never_unlinks_outside_evidence_dir(managed, tmp_path):
    client, engine = managed
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("do not delete", encoding="utf-8")
    with Session(engine) as db:
        job = JobRow(type="refresh_app", key="demo/app", status="done")
        db.add(job)
        db.commit()
        row = EvidenceRow(
            job_id=job.id,
            key="demo/app",
            kind="html",
            url="https://demo.com/outside",
            sha256="a" * 64,
            path=str(outside),
            created_at=utcnow(),
        )
        db.add(row)
        db.commit()
        evidence_id = row.id

    csrf = _login(client)
    response = client.post(PURGE_EVIDENCE_URL, json={"all": True}, headers=_headers(csrf))
    assert response.status_code == 200
    assert response.json() == {"removed": 1}
    assert outside.exists()

    with Session(engine) as db:
        assert db.get(EvidenceRow, evidence_id) is None


def test_purge_evidence_uses_runtime_retention_default(managed, tmp_path):
    client, engine = managed
    old_file = _evidence_file(tmp_path, "runtime-old.png")
    with Session(engine) as db:
        job = JobRow(type="refresh_app", key="demo/app", status="done")
        db.add(job)
        db.commit()
        db.add(
            EvidenceRow(
                job_id=job.id,
                key="demo/app",
                kind="html",
                url="https://demo.com/old",
                sha256="a" * 64,
                path=str(old_file),
                created_at=utcnow() - timedelta(days=10),
            )
        )
        settings_row = db.get(RuntimeSettingsRow, 1)
        assert settings_row is not None
        settings_row.data = {
            **(settings_row.data or {}),
            "evidence_retention_days": 5,
        }
        settings_row.version = 1
        db.commit()

    csrf = _login(client)
    response = client.post(PURGE_EVIDENCE_URL, json={}, headers=_headers(csrf))
    assert response.status_code == 200
    assert response.json() == {"removed": 1}
    assert not old_file.exists()


def test_purge_jobs_removes_old_finished_only(managed, tmp_path):
    client, engine = managed
    old = utcnow() - timedelta(days=60)
    done_file = _evidence_file(tmp_path, "done.png")
    failed_file = _evidence_file(tmp_path, "failed.png")
    queued_file = _evidence_file(tmp_path, "queued.png")
    with Session(engine) as db:
        done_job = JobRow(type="refresh_app", key="done", status="done", created_at=old)
        failed_job = JobRow(type="refresh_app", key="failed", status="failed", created_at=old)
        queued_job = JobRow(type="refresh_app", key="queued", status="queued", created_at=old)
        running_job = JobRow(type="refresh_app", key="running", status="running", created_at=old)
        db.add_all([done_job, failed_job, queued_job, running_job])
        db.commit()
        db.add_all(
            [
                EvidenceRow(
                    job_id=done_job.id,
                    key="done",
                    kind="html",
                    url="https://demo.com/done",
                    sha256="a" * 64,
                    path=str(done_file),
                    created_at=old,
                ),
                EvidenceRow(
                    job_id=failed_job.id,
                    key="failed",
                    kind="html",
                    url="https://demo.com/failed",
                    sha256="b" * 64,
                    path=str(failed_file),
                    created_at=old,
                ),
                EvidenceRow(
                    job_id=queued_job.id,
                    key="queued",
                    kind="html",
                    url="https://demo.com/queued",
                    sha256="c" * 64,
                    path=str(queued_file),
                    created_at=old,
                ),
            ]
        )
        db.commit()

    csrf = _login(client)
    response = client.post(PURGE_JOBS_URL, json={"older_than_days": 30}, headers=_headers(csrf))
    assert response.status_code == 200
    assert response.json() == {"removed": 2}
    assert not done_file.exists()
    assert not failed_file.exists()
    assert queued_file.exists()

    with Session(engine) as db:
        remaining = {job.key for job in db.scalars(select(JobRow)).all()}
        assert remaining == {"queued", "running"}
        assert [row.key for row in db.scalars(select(EvidenceRow)).all()] == ["queued"]
        audit = db.scalars(
            select(AuditRow).where(AuditRow.action == "maintenance.purge_jobs")
        ).one()
        assert audit.detail["removed"] == 2
        assert audit.detail["statuses"] == ["done", "failed"]

    invalid = client.post(
        PURGE_JOBS_URL,
        json={"statuses": ["queued"]},
        headers=_headers(csrf),
    )
    assert invalid.status_code == 400


def test_purge_audit_removes_old_rows_and_writes_new_audit(managed):
    client, engine = managed
    old = utcnow() - timedelta(days=120)
    with Session(engine) as db:
        db.add_all(
            [
                AuditRow(
                    actor="management",
                    action="old.action",
                    detail={},
                    created_at=old,
                ),
                AuditRow(
                    actor="management",
                    action="still.recent",
                    detail={},
                    created_at=utcnow() - timedelta(days=5),
                ),
            ]
        )
        db.commit()

    csrf = _login(client)
    response = client.post(PURGE_AUDIT_URL, json={"older_than_days": 90}, headers=_headers(csrf))
    assert response.status_code == 200
    assert response.json() == {"removed": 1}

    with Session(engine) as db:
        actions = [row.action for row in db.scalars(select(AuditRow)).all()]
        assert "old.action" not in actions
        assert "still.recent" in actions
        new_audit = db.scalars(
            select(AuditRow).where(AuditRow.action == "maintenance.purge_audit")
        ).one()
        assert new_audit.actor == "management"
        assert new_audit.detail["removed"] == 1


def test_storage_returns_three_sections(managed, tmp_path):
    client, _ = managed
    for section, name, data in (
        ("releases", "a.json", b"1234"),
        ("current", "index.json", b"12"),
    ):
        path = tmp_path / section
        path.mkdir(parents=True, exist_ok=True)
        (path / name).write_bytes(data)
    _evidence_file(tmp_path, "e.png", b"123456")

    _login(client)
    response = client.get(STORAGE_URL)
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"releases", "current", "evidence"}
    assert body["releases"] == {"bytes": 4, "files": 1}
    assert body["current"] == {"bytes": 2, "files": 1}
    assert body["evidence"] == {"bytes": 6, "files": 1}


def test_publish_returns_catalog_version_and_reuses_unchanged(managed, tmp_path):
    client, engine = managed
    with Session(engine) as db:
        _published_release(db)

    csrf = _login(client)
    first = client.post(PUBLISH_URL, json={"note": "first"}, headers=_headers(csrf))
    assert first.status_code == 200
    version = first.json()["catalog_version"]
    assert VERSION_RE.match(version)
    assert (tmp_path / "current" / "index.json").exists()

    second = client.post(PUBLISH_URL, json={}, headers=_headers(csrf))
    assert second.status_code == 200
    assert second.json()["catalog_version"] == version

    runs = client.get(PUBLISH_RUNS_URL)
    assert runs.status_code == 200
    items = runs.json()["items"]
    assert items[0]["catalog_version"] == version
    assert {"catalog_version", "stats", "key_id", "created_at"} <= set(items[0])

    with Session(engine) as db:
        audit = db.scalars(select(AuditRow).where(AuditRow.action == "publish")).all()
        assert len(audit) == 2
        assert audit[0].detail == {
            "version": version,
            "force": False,
            "note": "first",
        }
        assert audit[0].actor == "management"


def test_audit_list_filters_and_limits(managed):
    client, engine = managed
    with Session(engine) as db:
        db.add_all(
            [
                AuditRow(
                    actor="management",
                    action="publish",
                    key="alpha",
                    detail={"n": 1},
                ),
                AuditRow(
                    actor="management",
                    action="app.refresh",
                    key="beta",
                    detail={"n": 2},
                ),
                AuditRow(
                    actor="management",
                    action="publish",
                    key="beta",
                    detail={"n": 3},
                ),
            ]
        )
        db.commit()

    _login(client)

    body = client.get(AUDIT_URL).json()
    assert body["items"][0]["action"] == "login"
    assert [row["detail"]["n"] for row in body["items"] if "n" in row["detail"]] == [
        3,
        2,
        1,
    ]
    assert {"id", "actor", "action", "key", "detail", "created_at"} <= set(body["items"][0])

    assert [
        row["detail"]["n"]
        for row in client.get(AUDIT_URL, params={"action": "publish"}).json()["items"]
    ] == [3, 1]
    assert [
        row["detail"]["n"] for row in client.get(AUDIT_URL, params={"key": "alpha"}).json()["items"]
    ] == [1]
    limited = client.get(AUDIT_URL, params={"limit": 2}).json()["items"]
    assert limited[0]["action"] == "login"
    assert limited[1]["detail"]["n"] == 3


def test_audit_list_caps_at_200(managed):
    client, engine = managed
    with Session(engine) as db:
        db.add_all(
            [AuditRow(actor="management", action="noise", detail={"n": i}) for i in range(205)]
        )
        db.commit()

    _login(client)
    body = client.get(AUDIT_URL, params={"action": "noise", "limit": 1000}).json()
    assert len(body["items"]) == 200
    assert body["items"][0]["detail"]["n"] == 204


def test_destructive_maintenance_requires_positive_retention(managed):
    client, _ = managed
    csrf = _login(client)

    for days in (0, -1):
        assert (
            client.post(
                PURGE_EVIDENCE_URL,
                json={"older_than_days": days},
                headers=_headers(csrf),
            ).status_code
            == 400
        )
        assert (
            client.post(
                PURGE_JOBS_URL,
                json={"older_than_days": days},
                headers=_headers(csrf),
            ).status_code
            == 400
        )
        assert (
            client.post(
                PURGE_AUDIT_URL,
                json={"older_than_days": days},
                headers=_headers(csrf),
            ).status_code
            == 400
        )

    explicit_all = client.post(
        PURGE_EVIDENCE_URL,
        json={"all": True, "older_than_days": -1},
        headers=_headers(csrf),
    )
    assert explicit_all.status_code == 200


def test_mutations_require_csrf(managed):
    client, _ = managed
    _login(client)
    assert client.post(PUBLISH_URL, json={}).status_code == 403
    assert client.post(PURGE_EVIDENCE_URL, json={}).status_code == 403
    assert client.post(PRUNE_RELEASES_URL, json={"keep": 2}).status_code == 403
    assert client.post(PURGE_JOBS_URL, json={}).status_code == 403
    assert client.post(PURGE_AUDIT_URL, json={}).status_code == 403


def test_prune_releases_validates_keep(managed, tmp_path):
    client, _ = managed
    storage = LocalStorage(tmp_path, keep=5)
    for i in range(4):
        storage.publish({"index.json": b"{}"}, f"v{i}")

    csrf = _login(client)
    assert (
        client.post(PRUNE_RELEASES_URL, json={"keep": 0}, headers=_headers(csrf)).status_code == 400
    )
    assert (
        client.post(PRUNE_RELEASES_URL, json={"keep": 101}, headers=_headers(csrf)).status_code
        == 400
    )

    response = client.post(PRUNE_RELEASES_URL, json={"keep": 2}, headers=_headers(csrf))
    assert response.status_code == 200
    assert response.json() == {"removed": 2}
    assert (tmp_path / "current").exists()


def _make_client_without_signing_key(monkeypatch, tmp_path, key: str | None):
    monkeypatch.setenv("MANAGEMENT_UI_PASSWORD_HASH", hash_password("pw"))
    monkeypatch.setenv("SESSION_SECRET", "s" * 32)
    monkeypatch.setenv("CONFIG_SECRET", "c" * 32)
    monkeypatch.setenv("EVIDENCE_DIR", str(tmp_path / "evidence"))
    if key is None:
        monkeypatch.delenv("SIGNING_KEY_B64", raising=False)
    else:
        monkeypatch.setenv("SIGNING_KEY_B64", key)
    app = create_app(engine=_engine(), admin_token="secret", storage_root=str(tmp_path))
    return TestClient(app)


def test_publish_requires_signing_key(monkeypatch, tmp_path):
    client = _make_client_without_signing_key(monkeypatch, tmp_path, None)
    csrf = _login(client)
    response = client.post(PUBLISH_URL, json={}, headers=_headers(csrf))
    assert response.status_code == 400
    assert "SIGNING_KEY_B64" in response.json()["detail"]


def test_publish_rejects_invalid_signing_key(monkeypatch, tmp_path):
    client = _make_client_without_signing_key(monkeypatch, tmp_path, "not-base64")
    csrf = _login(client)
    response = client.post(PUBLISH_URL, json={}, headers=_headers(csrf))
    assert response.status_code == 400
    assert response.json()["detail"] == "invalid SIGNING_KEY_B64"


def test_purge_jobs_removes_relative_evidence_paths(managed, tmp_path):
    client, engine = managed
    old = utcnow() - timedelta(days=60)
    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    target = evidence_dir / "relative.png"
    target.write_bytes(b"evidence")
    with Session(engine) as db:
        job = JobRow(type="refresh_app", key="relative", status="done", created_at=old)
        db.add(job)
        db.commit()
        db.add(
            EvidenceRow(
                job_id=job.id,
                key="relative",
                kind="png",
                url="https://demo.com/relative",
                sha256="d" * 64,
                path="relative.png",
                created_at=old,
            )
        )
        db.commit()

    csrf = _login(client)
    response = client.post(PURGE_JOBS_URL, json={"older_than_days": 30}, headers=_headers(csrf))
    assert response.status_code == 200
    assert response.json() == {"removed": 1}
    assert not target.exists()
