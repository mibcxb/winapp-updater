import base64
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import init_db
from app.main import create_app
from app.models import AppRow, JobRow, ReleaseRow, SiteRequestRow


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
        s.add(
            AppRow(
                key="demo/unresolved",
                display_name="New App",
                aliases=[],
                publisher_names=["New Inc."],
                product_names=["New App"],
                exe_names=[],
                official_hosts=[],
                official_site=None,
                download_page=None,
                status="unresolved",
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


@pytest.fixture()
def client_with_engine(monkeypatch, tmp_path):
    monkeypatch.setenv("SIGNING_KEY_B64", base64.b64encode(bytes([7]) * 32).decode("ascii"))
    monkeypatch.setenv("SIGNING_KEY_ID", "test-2026-11")
    engine = _demo_engine()
    app = create_app(engine=engine, admin_token="secret", storage_root=str(tmp_path))
    return TestClient(app), engine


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


def test_hash_endpoint_rejects_missing_release(client):
    resp = client.post("/api/apps/demo/app/hash", headers={"X-Admin-Token": "secret"})
    assert resp.status_code == 409


def test_hash_endpoint_enqueues_backfill(client_with_engine):
    client, engine = client_with_engine
    with Session(engine) as s:
        s.add(
            ReleaseRow(
                key="demo/app",
                version="2.0",
                download={
                    "type": "direct",
                    "url": "https://demo.com/a.exe",
                    "sha256": None,
                },
                source_url="https://demo.com/",
                confidence=0.9,
                consecutive_hits=2,
                published=True,
            )
        )
        s.commit()

    resp = client.post("/api/apps/demo/app/hash", headers={"X-Admin-Token": "secret"})
    assert resp.status_code == 200
    assert resp.json()["job_id"]
    jobs = client.get("/api/jobs?key=demo/app", headers={"X-Admin-Token": "secret"}).json()["items"]
    assert jobs[0]["type"] == "hash_release"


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


def test_override_rejects_private_dns_resolution(client, monkeypatch):
    from app.urlguard import UrlRejected

    def reject(url, hosts):
        raise UrlRejected("private address")

    monkeypatch.setattr("app.api.validate_url", reject)
    resp = client.put(
        "/api/apps/demo/unresolved/override",
        headers={"X-Admin-Token": "secret"},
        json={"patch": {"official_site": "https://internal.example/"}, "note": "unsafe"},
    )
    assert resp.status_code == 400


def test_override_can_mark_download_unsigned(client):
    h = {"X-Admin-Token": "secret"}
    resp = client.put(
        "/api/apps/demo/app/override",
        headers=h,
        json={
            "patch": {"download": {"signature_required": False}},
            "note": "official installer is unsigned",
        },
    )
    assert resp.status_code == 200
    detail = client.get("/api/apps/demo/app", headers=h).json()
    assert detail["override"]["patch"]["download"]["signature_required"] is False


def test_override_can_adopt_site_for_unresolved_app(client, monkeypatch):
    monkeypatch.setattr("app.api.validate_url", lambda url, hosts: url)
    h = {"X-Admin-Token": "secret"}
    resp = client.put(
        "/api/apps/demo/unresolved/override",
        headers=h,
        json={
            "patch": {
                "official_site": "https://new.example/",
                "allowed_hosts": ["new.example"],
            },
            "note": "adopt official site",
        },
    )
    assert resp.status_code == 200
    detail = client.get("/api/apps/demo/unresolved", headers=h).json()
    assert detail["override"]["patch"]["official_site"] == "https://new.example/"


@pytest.mark.parametrize(
    "patch",
    [
        {"official_site": "http://new.example/"},
        {"official_site": "https://127.0.0.1/"},
        {"official_site": "https://new.example:8443/"},
        {"official_site": "https://user:pass@new.example/"},
        {"allowed_hosts": ["127.0.0.1"]},
        {"allowed_hosts": ["https://new.example"]},
        {"allowed_hosts": ["new.example/path"]},
    ],
)
def test_override_validation_for_unresolved_app(client, patch):
    resp = client.put(
        "/api/apps/demo/unresolved/override",
        headers={"X-Admin-Token": "secret"},
        json={"patch": patch, "note": "manual"},
    )
    assert resp.status_code == 400


@pytest.mark.parametrize(
    ("patch", "note"),
    [
        ({"status": "landing"}, ""),
        ({"unexpected": True}, "manual"),
        ({"official_site": "http://demo.com/"}, "manual"),
        ({"official_site": "https://evil.com/"}, "manual"),
        ({"download_page": "http://demo.com/download"}, "manual"),
        ({"fallback_url": "https://evil.com/"}, "manual"),
        ({"download": {"url": "https://evil.com/a.exe"}}, "manual"),
        ({"allowed_hosts": []}, "manual"),
        ({"allowed_hosts": ["evil.com"]}, "manual"),
        ({"allowed_hosts": ["demo.com.evil.com"]}, "manual"),
        ({"status": "bogus"}, "manual"),
        ({"download": "landing"}, "manual"),
        ({"download": {"type": "unavailable"}}, "manual"),
        ({"download": {"signature_required": "false"}}, "manual"),
        ({"match": "oops"}, "manual"),
        ({"latest": "oops", "latest_version": "9.9"}, "manual"),
    ],
)
def test_override_validation_rejects_invalid_patch(client, patch, note):
    resp = client.put(
        "/api/apps/demo/app/override",
        headers={"X-Admin-Token": "secret"},
        json={"patch": patch, "note": note},
    )
    assert resp.status_code == 400


def test_override_deep_merges_into_published_entry(client, tmp_path):
    h = {"X-Admin-Token": "secret"}
    resp = client.put(
        "/api/apps/demo/app/override",
        headers=h,
        json={
            "patch": {
                "display_name": "Demo Override",
                "allowed_hosts": ["dl.demo.com"],
                "download": {"type": "landing", "install_args": "/S"},
                "latest": {"version": "8.8", "consecutive_hits": 4},
                "latest_version": "9.9",
                "match": {"exe_names": ["new.exe"]},
            },
            "note": "manual",
        },
    )
    assert resp.status_code == 200
    assert client.post("/api/publish", headers=h).status_code == 200

    apps = [
        app
        for path in (tmp_path / "current").glob("shard-*.json")
        for app in json.loads(path.read_text(encoding="utf-8"))["apps"]
    ]
    entry = next(app for app in apps if app["key"] == "demo/app")
    assert entry["display_name"] == "Demo Override"
    assert entry["allowed_hosts"] == ["dl.demo.com"]
    assert entry["download"]["type"] == "landing"
    assert entry["download"]["install_args"] == "/S"
    assert entry["latest"]["version"] == "9.9"
    assert entry["latest"]["consecutive_hits"] == 4
    assert entry["match"]["exe_names"] == ["new.exe"]
    assert entry["match"]["publisher_names"] == ["Demo Inc."]


def test_override_without_allowed_hosts_derives_them_from_urls(client, tmp_path, monkeypatch):
    monkeypatch.setattr("app.api.validate_url", lambda url, hosts: url)
    h = {"X-Admin-Token": "secret"}
    resp = client.put(
        "/api/apps/demo/unresolved/override",
        headers=h,
        json={
            "patch": {
                "status": "landing",
                "official_site": "https://new.example/download/",
                "download": {
                    "type": "direct",
                    "url": "https://cdn.new.example/app.exe",
                    "kind": "exe",
                },
            },
            "note": "manual",
        },
    )
    assert resp.status_code == 200
    assert client.post("/api/publish", headers=h).status_code == 200
    apps = [
        app
        for path in (tmp_path / "current").glob("shard-*.json")
        for app in json.loads(path.read_text(encoding="utf-8"))["apps"]
    ]
    entry = next(app for app in apps if app["key"] == "demo/unresolved")
    assert entry["allowed_hosts"] == ["new.example"]
    assert entry["official_site"] == "https://new.example/download/"
    assert entry["download"]["type"] == "direct"
    assert entry["download"]["url"] == "https://cdn.new.example/app.exe"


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


def test_dev_token_is_rejected_at_startup(monkeypatch, tmp_path):
    monkeypatch.setenv("ADMIN_TOKEN", "dev-token")
    with pytest.raises(RuntimeError, match="dev-token"):
        create_app(engine=_demo_engine(), storage_root=str(tmp_path))


def test_submit_site_request_creates_pending_and_job(client, monkeypatch):
    monkeypatch.setattr("app.api.validate_url", lambda url, hosts: url)
    resp = client.post(
        "/api/site-requests",
        json={
            "display_name": "New App",
            "publisher": "New Inc.",
            "product_name": "New App",
            "exe_name": "new.exe",
            "version": "2.0",
            "url": "https://new.example/download",
        },
    )
    assert resp.status_code == 202
    request_id = resp.json()["request_id"]
    assert len(request_id) == 32

    public = client.get(f"/api/site-requests/{request_id}")
    assert public.status_code == 200
    assert public.json()["status"] == "pending"
    assert public.json()["submitted_url"] == "https://new.example/download"

    admin = client.get("/api/site-requests", headers={"X-Admin-Token": "secret"})
    assert admin.status_code == 200
    assert admin.json()["items"][0]["request_id"] == request_id

    jobs = client.get(
        f"/api/jobs?key=site-request/{request_id}",
        headers={"X-Admin-Token": "secret"},
    ).json()["items"]
    assert len(jobs) == 1
    assert jobs[0]["type"] == "parse_site_request"


def test_site_request_submit_deduplicates(client, monkeypatch):
    monkeypatch.setattr("app.api.validate_url", lambda url, hosts: url)
    body = {"display_name": "New App", "url": "https://new.example/"}
    first = client.post("/api/site-requests", json=body)
    second = client.post("/api/site-requests", json=body)
    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["request_id"] == second.json()["request_id"]
    items = client.get("/api/site-requests", headers={"X-Admin-Token": "secret"}).json()["items"]
    assert len(items) == 1


def test_site_request_resubmit_after_approval_creates_new_request(
    client_with_engine, monkeypatch
):
    client, engine = client_with_engine
    monkeypatch.setattr("app.api.validate_url", lambda url, hosts: url)
    body = {"display_name": "New App", "url": "https://new.example/"}

    first = client.post("/api/site-requests", json=body)
    assert first.status_code == 202
    first_id = first.json()["request_id"]

    with Session(engine) as session:
        row = session.get(SiteRequestRow, first_id)
        row.status = "approved"
        session.commit()

    second = client.post("/api/site-requests", json=body)
    assert second.status_code == 202
    assert second.json()["request_id"] != first_id
    assert second.json()["status"] == "pending"

    items = client.get(
        "/api/site-requests", headers={"X-Admin-Token": "secret"}
    ).json()["items"]
    assert len(items) == 2


def test_site_request_rate_limit(monkeypatch, tmp_path):
    monkeypatch.setenv("SITE_REQUEST_RATE_LIMIT", "1")
    monkeypatch.setenv("SIGNING_KEY_B64", base64.b64encode(bytes([7]) * 32).decode("ascii"))
    monkeypatch.setattr("app.api.validate_url", lambda url, hosts: url)
    app = create_app(engine=_demo_engine(), admin_token="secret", storage_root=str(tmp_path))
    client = TestClient(app)
    body = {"display_name": "New App", "url": "https://new.example/"}
    assert (
        client.post("/api/site-requests", json=body, headers={"User-Agent": "agent-a"}).status_code
        == 202
    )
    assert (
        client.post("/api/site-requests", json=body, headers={"User-Agent": "agent-b"}).status_code
        == 429
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://new.example/",
        "https://127.0.0.1/",
        "https://new.example:8443/",
        "https://user:pass@new.example/",
    ],
)
def test_submit_rejects_unsafe_urls(client, url):
    resp = client.post(
        "/api/site-requests",
        json={"display_name": "New App", "url": url},
    )
    assert resp.status_code == 400


def test_submit_rejects_private_resolution(client, monkeypatch):
    from app.urlguard import UrlRejected

    def reject(url, hosts):
        raise UrlRejected("private address")

    monkeypatch.setattr("app.api.validate_url", reject)
    resp = client.post(
        "/api/site-requests",
        json={"display_name": "New App", "url": "https://internal.example/"},
    )
    assert resp.status_code == 400


def test_approve_site_request_creates_landing_app_and_refresh_job(client_with_engine, monkeypatch):
    client, engine = client_with_engine
    monkeypatch.setattr("app.api.validate_url", lambda url, hosts: url)
    request_id = "a" * 32
    with Session(engine) as s:
        s.add(
            SiteRequestRow(
                id=request_id,
                display_name="New App",
                publisher="New Inc.",
                product_name="New App",
                exe_name="new.exe",
                version="2.0",
                url="https://new.example/download",
                status="parsed",
                submitter_hash="b" * 32,
                result={
                    "source_url": "https://new.example/download",
                    "version": "2.0",
                },
            )
        )
        s.commit()

    resp = client.post(
        f"/api/site-requests/{request_id}/approve",
        headers={"X-Admin-Token": "secret"},
        json={"note": "looks official"},
    )
    assert resp.status_code == 200
    key = resp.json()["key"]

    with Session(engine) as s:
        app = s.get(AppRow, key)
        assert app is not None
        assert app.official_site == "https://new.example/download"
        assert app.official_hosts == ["new.example"]
        assert app.status == "landing"
        assert s.get(SiteRequestRow, request_id).status == "approved"
        assert s.query(JobRow).filter(JobRow.type == "refresh_app", JobRow.key == key).count() == 1


def test_reject_site_request(client_with_engine):
    client, engine = client_with_engine
    request_id = "c" * 32
    with Session(engine) as s:
        s.add(
            SiteRequestRow(
                id=request_id,
                display_name="Bad App",
                url="https://bad.example/",
                status="parsed",
                submitter_hash="d" * 32,
            )
        )
        s.commit()

    resp = client.post(
        f"/api/site-requests/{request_id}/reject",
        headers={"X-Admin-Token": "secret"},
        json={"note": "spoofed"},
    )
    assert resp.status_code == 200
    with Session(engine) as s:
        assert s.get(SiteRequestRow, request_id).status == "rejected"


def test_invalid_signing_key_returns_400(monkeypatch, tmp_path):
    monkeypatch.setenv("SIGNING_KEY_B64", "not-base64")
    app = create_app(engine=_demo_engine(), admin_token="secret", storage_root=str(tmp_path))
    client = TestClient(app)
    resp = client.post("/api/publish", headers={"X-Admin-Token": "secret"})
    assert resp.status_code == 400
