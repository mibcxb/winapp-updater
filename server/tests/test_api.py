import base64
import json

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


def test_override_can_adopt_site_for_unresolved_app(client):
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


def test_override_without_allowed_hosts_derives_them_from_urls(client, tmp_path):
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


def test_invalid_signing_key_returns_400(monkeypatch, tmp_path):
    monkeypatch.setenv("SIGNING_KEY_B64", "not-base64")
    app = create_app(engine=_demo_engine(), admin_token="secret", storage_root=str(tmp_path))
    client = TestClient(app)
    resp = client.post("/api/publish", headers={"X-Admin-Token": "secret"})
    assert resp.status_code == 400
