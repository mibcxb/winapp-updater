from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.main import create_app
from app.management.auth import hash_password
from app.models import AppRow, AuditRow, EvidenceRow, JobRow, SiteRequestRow, utcnow

LOGIN_URL = "/management/api/login"
SESSION_URL = "/management/api/session"
JOBS_URL = "/management/api/jobs"
EVIDENCE_URL = "/management/api/evidence"
SITE_REQUESTS_URL = "/management/api/site-requests"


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


def _job(**kwargs) -> JobRow:
    return JobRow(
        type=kwargs.pop("type", "refresh_app"),
        key=kwargs.pop("key", "alpha"),
        status=kwargs.pop("status", "queued"),
        attempts=kwargs.pop("attempts", 0),
        error=kwargs.pop("error", None),
        run_after=kwargs.pop("run_after", utcnow()),
        locked_by=kwargs.pop("locked_by", None),
    )


def _site_request(request_id: str, *, status: str, **kwargs) -> SiteRequestRow:
    return SiteRequestRow(
        id=request_id,
        display_name=kwargs.pop("display_name", "New App"),
        publisher=kwargs.pop("publisher", "New Inc."),
        product_name=kwargs.pop("product_name", "New App"),
        exe_name=kwargs.pop("exe_name", None),
        version=kwargs.pop("version", None),
        url=kwargs.pop("url", "https://new.example/download"),
        status=status,
        submitter_hash=kwargs.pop("submitter_hash", "b" * 32),
        result=kwargs.pop("result", {}),
        note=kwargs.pop("note", ""),
        error=kwargs.pop("error", None),
    )


def test_management_jobs_require_session(managed):
    client, _ = managed
    assert client.get(JOBS_URL).status_code == 401
    assert client.get(f"{JOBS_URL}/1").status_code == 401


def test_jobs_list_filters_and_caps(managed):
    client, engine = managed
    with Session(engine) as db:
        db.add_all(
            [
                _job(key="alpha", status="queued"),
                _job(key="beta", status="failed", attempts=3, error="boom"),
                _job(key="alpha", type="hash_release", status="done"),
            ]
        )
        db.add_all(_job(key=f"cap-{index}", type="cleanup", status="done") for index in range(205))
        db.commit()

    _login(client)

    body = client.get(JOBS_URL).json()
    assert len(body["items"]) == 200
    assert set(body["items"][0]) == {
        "id",
        "type",
        "type_label",
        "type_description",
        "key",
        "app_name",
        "status",
        "attempts",
        "error",
        "summary",
        "run_after",
        "created_at",
        "finished_at",
        "duration_ms",
    }

    failed = client.get(JOBS_URL, params={"status": "failed"}).json()["items"]
    assert [(row["key"], row["error"], row["attempts"]) for row in failed] == [("beta", "boom", 3)]

    by_type = client.get(JOBS_URL, params={"type": "refresh_app"}).json()["items"]
    assert {row["key"] for row in by_type} == {"alpha", "beta"}

    by_key = client.get(JOBS_URL, params={"key": "alpha"}).json()["items"]
    assert {row["type"] for row in by_key} == {"refresh_app", "hash_release"}

    combined = client.get(
        JOBS_URL, params={"status": "done", "type": "hash_release", "key": "alpha"}
    ).json()["items"]
    assert len(combined) == 1
    assert combined[0]["type"] == "hash_release"


def test_job_detail_returns_fields_and_404(managed):
    client, engine = managed
    with Session(engine) as db:
        job = _job(key="alpha", status="running", attempts=2, locked_by="worker-1")
        db.add(job)
        db.commit()
        job_id = job.id

    _login(client)
    body = client.get(f"{JOBS_URL}/{job_id}").json()
    assert set(body) == {
        "id",
        "type",
        "type_label",
        "type_description",
        "key",
        "app_name",
        "status",
        "attempts",
        "error",
        "summary",
        "run_after",
        "created_at",
        "finished_at",
        "duration_ms",
        "locked_by",
        "locked_at",
        "payload",
        "result",
        "evidence_count",
        "app",
        "release",
    }
    assert body["id"] == job_id
    assert body["status"] == "running"
    assert body["attempts"] == 2
    assert body["locked_by"] == "worker-1"
    assert body["run_after"] is not None
    assert body["created_at"] is not None

    assert client.get(f"{JOBS_URL}/999999").status_code == 404


def test_job_detail_includes_app_release_and_result(managed):
    client, engine = managed
    with Session(engine) as db:
        app = AppRow(
            key="alpha",
            display_name="Alpha Tool",
            official_site="https://alpha.example/",
            official_hosts=["alpha.example"],
            status="landing",
        )
        db.add(app)
        job = _job(key="alpha", status="done")
        job.payload = {
            "result": {
                "outcome": "persisted",
                "message": "已写入版本 1.2.3，等待连续命中",
                "version": "1.2.3",
            },
            "duration_ms": 1234.5,
        }
        db.add(job)
        db.commit()
        job_id = job.id

    _login(client)

    items = client.get(JOBS_URL).json()["items"]
    row = next(item for item in items if item["id"] == job_id)
    assert row["type_label"] == "刷新应用"
    assert row["app_name"] == "Alpha Tool"
    assert row["summary"] == "已写入版本 1.2.3，等待连续命中"

    body = client.get(f"{JOBS_URL}/{job_id}").json()
    assert body["app"]["display_name"] == "Alpha Tool"
    assert body["result"]["version"] == "1.2.3"
    assert body["evidence_count"] == 0
    assert body["release"] is None


def test_job_evidence_omits_absolute_paths(managed, tmp_path):
    client, engine = managed
    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir(parents=True)
    path = evidence_dir / "page.html"
    path.write_text("<html>evidence</html>", encoding="utf-8")

    with Session(engine) as db:
        job = _job(key="alpha")
        db.add(job)
        db.flush()
        db.add(
            EvidenceRow(
                job_id=job.id,
                key="alpha",
                kind="html",
                url="https://alpha.example/download",
                sha256="a" * 64,
                path=str(path),
            )
        )
        db.commit()
        job_id = job.id

    _login(client)
    response = client.get(f"{JOBS_URL}/{job_id}/evidence")
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert set(items[0]) == {"id", "kind", "url", "sha256"}
    assert items[0]["kind"] == "html"
    assert items[0]["id"] > 0
    assert str(path) not in response.text
    assert "path" not in items[0]

    assert client.get(f"{JOBS_URL}/999999/evidence").status_code == 404


@pytest.mark.parametrize(
    ("suffix", "media_type"),
    [
        (".png", "image/png"),
        (".json", "application/json"),
        (".html", "text/plain"),
        (".bin", "application/octet-stream"),
    ],
)
def test_evidence_serves_file_content(managed, tmp_path, suffix, media_type):
    client, engine = managed
    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir(parents=True)
    path = evidence_dir / f"artifact{suffix}"
    payload = b"evidence-payload"
    path.write_bytes(payload)

    with Session(engine) as db:
        job = _job(key="alpha")
        db.add(job)
        db.flush()
        row = EvidenceRow(
            job_id=job.id,
            key="alpha",
            kind="html",
            url="https://alpha.example/download",
            sha256="a" * 64,
            path=str(path),
        )
        db.add(row)
        db.commit()
        evidence_id = row.id

    _login(client)
    response = client.get(f"{EVIDENCE_URL}/{evidence_id}")
    assert response.status_code == 200
    assert response.content == payload
    assert response.headers["content-type"].startswith(media_type)

    assert client.get(f"{EVIDENCE_URL}/999999").status_code == 404


def test_evidence_html_is_not_served_as_executable_html(managed, tmp_path):
    client, engine = managed
    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir(parents=True)
    payload = b"<html><script>alert(1)</script></html>"
    path = evidence_dir / "captured.html"
    path.write_bytes(payload)

    with Session(engine) as db:
        job = _job(key="alpha")
        db.add(job)
        db.flush()
        row = EvidenceRow(
            job_id=job.id,
            key="alpha",
            kind="html",
            url="https://alpha.example/download",
            sha256="a" * 64,
            path=str(path),
        )
        db.add(row)
        db.commit()
        evidence_id = row.id

    _login(client)
    response = client.get(f"{EVIDENCE_URL}/{evidence_id}")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.content == payload


def test_evidence_outside_evidence_dir_returns_404(managed, tmp_path):
    client, engine = managed
    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir(parents=True)
    outside = tmp_path / "outside.html"
    outside.write_text("secret", encoding="utf-8")

    with Session(engine) as db:
        job = _job(key="alpha")
        db.add(job)
        db.flush()
        traversal = EvidenceRow(
            job_id=job.id,
            key="alpha",
            kind="html",
            url="https://alpha.example/download",
            sha256="a" * 64,
            path="../../etc/passwd",
        )
        sibling = EvidenceRow(
            job_id=job.id,
            key="alpha",
            kind="html",
            url="https://alpha.example/download",
            sha256="b" * 64,
            path=str(outside),
        )
        db.add_all([traversal, sibling])
        db.commit()
        traversal_id = traversal.id
        sibling_id = sibling.id

    _login(client)
    assert client.get(f"{EVIDENCE_URL}/{traversal_id}").status_code == 404
    assert client.get(f"{EVIDENCE_URL}/{sibling_id}").status_code == 404


def test_site_requests_list_and_filter(managed):
    client, engine = managed
    with Session(engine) as db:
        db.add_all(
            [
                _site_request("a" * 32, status="parsed", version="2.0"),
                _site_request("b" * 32, status="approved", note="ok"),
                _site_request("c" * 32, status="rejected", note="spoofed"),
            ]
        )
        db.commit()

    _login(client)
    body = client.get(SITE_REQUESTS_URL).json()
    assert len(body["items"]) == 3
    assert set(body["items"][0]) == {
        "request_id",
        "status",
        "display_name",
        "publisher",
        "product_name",
        "exe_name",
        "version",
        "url",
        "result",
        "note",
        "error",
        "created_at",
    }

    parsed = client.get(SITE_REQUESTS_URL, params={"status": "parsed"}).json()["items"]
    assert [row["request_id"] for row in parsed] == ["a" * 32]
    assert parsed[0]["version"] == "2.0"

    approved = client.get(SITE_REQUESTS_URL, params={"status": "approved"}).json()["items"]
    assert [row["request_id"] for row in approved] == ["b" * 32]
    assert approved[0]["note"] == "ok"


def test_approve_requires_parsed_and_creates_landing_app(managed, monkeypatch):
    client, engine = managed
    csrf = _login(client)
    monkeypatch.setattr("app.api.validate_url", lambda url, hosts: url)

    with Session(engine) as db:
        db.add(
            _site_request(
                "a" * 32,
                status="parsed",
                exe_name="new.exe",
                version="2.0",
                result={"source_url": "https://new.example/download", "version": "2.0"},
            )
        )
        db.add(_site_request("p" * 32, status="pending"))
        db.commit()

    response = client.post(
        f"{SITE_REQUESTS_URL}/{'a' * 32}/approve",
        json={"note": "looks official"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    key = response.json()["key"]
    assert key == "new-inc/new-app"

    with Session(engine) as db:
        app = db.get(AppRow, key)
        assert app is not None
        assert app.official_site == "https://new.example/download"
        assert app.official_hosts == ["new.example"]
        assert app.status == "landing"
        request = db.get(SiteRequestRow, "a" * 32)
        assert request.status == "approved"
        assert request.note == "looks official"
        assert db.query(JobRow).filter(JobRow.type == "refresh_app", JobRow.key == key).count() == 1

    pending = client.post(
        f"{SITE_REQUESTS_URL}/{'p' * 32}/approve",
        json={"note": "no"},
        headers={"X-CSRF-Token": csrf},
    )
    assert pending.status_code == 409


def test_approve_reuses_existing_app_by_official_host(managed, monkeypatch):
    client, engine = managed
    csrf = _login(client)
    monkeypatch.setattr("app.api.validate_url", lambda url, hosts: url)

    with Session(engine) as db:
        db.add(
            AppRow(
                key="7zip/7zip",
                display_name="7-Zip",
                aliases=[],
                publisher_names=["Igor Pavlov"],
                product_names=["7-Zip"],
                exe_names=[],
                official_site="https://www.7-zip.org/",
                official_hosts=["7-zip.org"],
                status="stale",
                next_run_at=utcnow(),
                fail_streak=3,
            )
        )
        db.add(
            _site_request(
                "h" * 32,
                status="parsed",
                display_name="7-Zip 24.09 (x64)",
                publisher="Igor Pavlov",
                product_name=None,
                exe_name="7zFM.exe",
                url="https://www.7-zip.org/",
                result={"source_url": "https://www.7-zip.org/download.html"},
            )
        )
        db.commit()

    response = client.post(
        f"{SITE_REQUESTS_URL}/{'h' * 32}/approve",
        json={"note": "official site"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json()["key"] == "7zip/7zip"

    with Session(engine) as db:
        assert db.query(AppRow).count() == 1
        app = db.get(AppRow, "7zip/7zip")
        assert app.display_name == "7-Zip"
        assert app.official_site == "https://www.7-zip.org/"
        assert app.official_hosts == ["7-zip.org"]
        assert app.status == "landing"
        assert app.fail_streak == 0
        assert app.exe_names == ["7zFM.exe"]
        assert db.get(SiteRequestRow, "h" * 32).status == "approved"
        assert (
            db.query(JobRow).filter(JobRow.type == "refresh_app", JobRow.key == "7zip/7zip").count()
            == 1
        )


def test_approve_same_host_different_product_stays_separate(managed, monkeypatch):
    client, engine = managed
    csrf = _login(client)
    monkeypatch.setattr("app.api.validate_url", lambda url, hosts: url)

    with Session(engine) as db:
        db.add(
            AppRow(
                key="google/chrome",
                display_name="Google Chrome",
                official_site="https://www.google.com/chrome/",
                official_hosts=["google.com"],
                status="landing",
            )
        )
        db.add(
            _site_request(
                "k" * 32,
                status="parsed",
                display_name="Google Drive",
                publisher="Google",
                product_name="Google Drive",
                url="https://www.google.com/drive/",
                result={"source_url": "https://www.google.com/drive/"},
            )
        )
        db.commit()

    response = client.post(
        f"{SITE_REQUESTS_URL}/{'k' * 32}/approve",
        json={"note": "drive"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    key = response.json()["key"]
    assert key != "google/chrome"

    with Session(engine) as db:
        assert db.query(AppRow).count() == 2
        drive = db.get(AppRow, key)
        assert drive.display_name == "Google Drive"
        assert drive.official_site == "https://www.google.com/drive/"

    missing = client.post(
        f"{SITE_REQUESTS_URL}/{'z' * 32}/approve",
        json={"note": "no"},
        headers={"X-CSRF-Token": csrf},
    )
    assert missing.status_code == 404

    without_csrf = client.post(f"{SITE_REQUESTS_URL}/{'p' * 32}/approve", json={"note": "no"})
    assert without_csrf.status_code == 403


def test_management_site_request_audits_use_management_actor(managed, monkeypatch):
    client, engine = managed
    csrf = _login(client)
    monkeypatch.setattr("app.api.validate_url", lambda url, hosts: url)

    with Session(engine) as db:
        db.add(
            _site_request(
                "e" * 32,
                status="parsed",
                result={"source_url": "https://audit.example/download"},
            )
        )
        db.add(_site_request("f" * 32, status="parsed"))
        db.commit()

    approved = client.post(
        f"{SITE_REQUESTS_URL}/{'e' * 32}/approve",
        json={"note": "ok"},
        headers={"X-CSRF-Token": csrf},
    )
    assert approved.status_code == 200

    rejected = client.post(
        f"{SITE_REQUESTS_URL}/{'f' * 32}/reject",
        json={"note": "no"},
        headers={"X-CSRF-Token": csrf},
    )
    assert rejected.status_code == 200

    with Session(engine) as db:
        audit_actors = {
            (row.action, row.actor)
            for row in db.query(AuditRow)
            .filter(AuditRow.action.in_(("site_request.approve", "site_request.reject")))
            .all()
        }
    assert ("site_request.approve", "management") in audit_actors
    assert ("site_request.reject", "management") in audit_actors


def test_reject_rejects_finalized_requests(managed):
    client, engine = managed
    csrf = _login(client)

    with Session(engine) as db:
        db.add(_site_request("c" * 32, status="parsed"))
        db.add(_site_request("d" * 32, status="approved"))
        db.commit()

    response = client.post(
        f"{SITE_REQUESTS_URL}/{'c' * 32}/reject",
        json={"note": "spoofed"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200

    with Session(engine) as db:
        row = db.get(SiteRequestRow, "c" * 32)
        assert row.status == "rejected"
        assert row.note == "spoofed"

    again = client.post(
        f"{SITE_REQUESTS_URL}/{'c' * 32}/reject",
        json={"note": "again"},
        headers={"X-CSRF-Token": csrf},
    )
    assert again.status_code == 409

    already_approved = client.post(
        f"{SITE_REQUESTS_URL}/{'d' * 32}/reject",
        json={"note": "late"},
        headers={"X-CSRF-Token": csrf},
    )
    assert already_approved.status_code == 409

    unauthenticated = TestClient(client.app).post(
        f"{SITE_REQUESTS_URL}/{'d' * 32}/reject", json={"note": "late"}
    )
    assert unauthenticated.status_code == 401


def test_job_detail_for_maintenance_job_has_no_app(managed):
    client, engine = managed
    with Session(engine) as db:
        job = _job(key="__maintenance__", type="cleanup", status="done")
        job.payload = {"finished_at": "2026-12-11T00:00:00Z", "duration_ms": 12.0}
        db.add(job)
        db.commit()
        job_id = job.id

    _login(client)
    items = client.get(JOBS_URL).json()["items"]
    assert [item["app_name"] for item in items] == [None]

    body = client.get(f"{JOBS_URL}/{job_id}").json()
    assert body["app"] is None
    assert body["release"] is None
    assert body["app_name"] is None
    assert body["finished_at"] == "2026-12-11T00:00:00Z"


def test_failed_job_without_error_uses_status_summary(managed):
    client, engine = managed
    with Session(engine) as db:
        db.add(_job(key="alpha", status="failed", error=None))
        db.commit()
    _login(client)
    row = client.get(JOBS_URL).json()["items"][0]
    assert row["summary"] == "\u6267\u884c\u5931\u8d25"
