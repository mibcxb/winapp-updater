from __future__ import annotations

import base64
import secrets
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import worker as worker_module
from app.config import Settings
from app.crawl import FakeCrawler, Link, Page
from app.db import init_db
from app.extract import Candidate
from app.gates import GateOutcome
from app.jobs import MAX_ATTEMPTS, enqueue
from app.llm import FakeLlm
from app.main import create_app
from app.management import analysis as analysis_service
from app.management.auth import hash_password
from app.models import AnalysisRow, AppRow, JobRow, RuntimeSettingsRow, utcnow
from app.pipeline import Deps, handle_job
from app.publish import LocalStorage
from app.sign import derive_test_key

ANALYSES_URL = "/management/api/analyses"
LOGIN_URL = "/management/api/login"
SESSION_URL = "/management/api/session"

CANDIDATE = {
    "version": "2.0",
    "release_date": "2026-01-01",
    "download_url": "https://demo.com/a.exe",
    "arch": "x64",
    "kind": "exe",
    "size": 123,
    "confidence": 0.9,
    "source_url": "https://demo.com/download",
    "evidence_quote": "Version 2.0",
}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


@pytest.fixture()
def session():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    init_db(engine)
    with Session(engine) as db:
        yield db


def _app(session: Session, key: str = "demo", **overrides) -> AppRow:
    values = {
        "key": key,
        "display_name": "Demo",
        "aliases": [],
        "publisher_names": ["Demo Inc."],
        "product_names": ["Demo"],
        "exe_names": ["demo.exe"],
        "official_site": "https://demo.com/",
        "official_hosts": ["demo.com"],
        "download_page": None,
        "status": "landing",
        "tier": "normal",
        "next_run_at": utcnow(),
        "fail_streak": 0,
    }
    values.update(overrides)
    row = AppRow(**values)
    session.add(row)
    session.commit()
    return row


def _analysis(
    session: Session,
    *,
    status: str = "queued",
    result: dict | None = None,
    app_key: str | None = "demo",
    target_type: str = "app",
    url: str = "https://demo.com/",
) -> AnalysisRow:
    row = AnalysisRow(
        id=secrets.token_hex(16),
        target_type=target_type,
        app_key=app_key,
        url=url,
        status=status,
        result=dict(result or {}),
    )
    session.add(row)
    session.commit()
    return row


def _job(session: Session, analysis: AnalysisRow) -> JobRow:
    job_id = enqueue(session, "analyze_site", f"analysis/{analysis.id}")
    assert job_id is not None
    return session.get(JobRow, job_id)


def _deps(tmp_path, *, pages=None, llm_responses=None, **overrides) -> Deps:
    deps = Deps(
        search=object(),
        crawler=FakeCrawler(pages or {}),
        llm=FakeLlm(llm_responses or []),
        storage=LocalStorage(tmp_path, keep=5),
        signing_key=derive_test_key(),
        key_id="test",
        evidence_dir=tmp_path / "evidence",
        required_hits=1,
    )
    deps.validate_url = lambda url, hosts: url
    deps.head_check = lambda *args, **kwargs: None
    for name, value in overrides.items():
        setattr(deps, name, value)
    return deps


def _home_and_download() -> dict[str, Page]:
    home = Page(
        url="https://demo.com/",
        html="<html>Demo App</html>",
        text="Demo App 官网",
        links=[Link(href="https://demo.com/download", text="下载最新版本")],
    )
    download = Page(
        url="https://demo.com/download",
        html="<html>Version 2.0</html>",
        text="Version 2.0",
        links=[],
    )
    return {home.url: home, download.url: download}


# ---------------------------------------------------------------------------
# pipeline: _analyze_site
# ---------------------------------------------------------------------------


def test_analyze_site_parses_and_writes_result(session, tmp_path):
    _app(session)
    analysis = _analysis(session, status="queued")
    job = _job(session, analysis)
    deps = _deps(
        tmp_path,
        pages=_home_and_download(),
        llm_responses=[
            {"download_page_url": "https://demo.com/download"},
            {
                "version": "2.0",
                "download_url": None,
                "confidence": 0.9,
                "evidence_quote": "Version 2.0",
            },
        ],
    )

    handle_job(session, job, deps)

    session.expire_all()
    analysis = session.get(AnalysisRow, analysis.id)
    assert analysis.status == "parsed"
    assert analysis.error is None
    assert analysis.result["version"] == "2.0"
    assert analysis.result["confidence"] == 0.9
    assert analysis.result["app_key"] == "demo"
    assert analysis.result["source_url"] == "https://demo.com/download"
    gate = analysis.result["gate"]
    assert {"publish", "status", "reasons", "persist", "download_type"} <= set(gate)
    assert session.get(JobRow, job.id).status == "done"


def test_analyze_site_survives_evidence_failure(session, tmp_path, monkeypatch):
    _app(session)
    analysis = _analysis(session, status="queued")
    job = _job(session, analysis)
    deps = _deps(
        tmp_path,
        pages=_home_and_download(),
        llm_responses=[
            {"download_page_url": "https://demo.com/download"},
            {
                "version": "2.0",
                "download_url": None,
                "confidence": 0.9,
                "evidence_quote": "Version 2.0",
            },
        ],
    )

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("app.pipeline.record_evidence", boom)

    handle_job(session, job, deps)

    session.expire_all()
    analysis = session.get(AnalysisRow, analysis.id)
    assert analysis.status == "parsed"
    assert analysis.error is None
    assert analysis.result["version"] == "2.0"
    assert session.get(JobRow, job.id).status == "done"


def test_analyze_site_url_target_uses_static_crawler(session, tmp_path, monkeypatch):
    analysis = _analysis(
        session,
        status="queued",
        app_key=None,
        target_type="url",
        url="https://other.example/download",
    )
    job = _job(session, analysis)
    deps = _deps(
        tmp_path,
        llm_responses=[
            {
                "version": "1.1",
                "download_url": None,
                "confidence": 0.8,
                "evidence_quote": "Version 1.1",
            }
        ],
    )
    created: dict = {}

    class FakeStatic:
        def __init__(self, hosts, max_bytes, timeout):
            created.update(hosts=hosts, max_bytes=max_bytes, timeout=timeout)

        def fetch(self, url):
            return Page(
                url=url,
                html="<html>Version 1.1</html>",
                text="Version 1.1",
                links=[],
            )

    monkeypatch.setattr("app.pipeline.StaticCrawler", FakeStatic)

    handle_job(session, job, deps)

    session.expire_all()
    analysis = session.get(AnalysisRow, analysis.id)
    assert analysis.status == "parsed"
    assert analysis.result["version"] == "1.1"
    assert created["hosts"] == ["other.example"]


def test_analyze_site_preview_includes_source_domain_outside_official_hosts(
    session, tmp_path, monkeypatch
):
    _app(
        session,
        official_site="https://downloads.other.example/latest",
        official_hosts=["demo.com"],
    )
    analysis = _analysis(session, status="queued")
    job = _job(session, analysis)
    deps = _deps(tmp_path)
    captured: dict = {}

    def fake_extract(*args, **kwargs):
        return Candidate(
            version="2.0",
            release_date=None,
            download_url="https://demo.com/a.exe",
            arch="x64",
            kind="exe",
            size=1,
            confidence=0.9,
            source_url="https://downloads.other.example/latest",
            evidence_quote="2.0",
        )

    def fake_evaluate(candidate, previous, hosts, required_hits, hits, **kwargs):
        captured["hosts"] = list(hosts)
        return GateOutcome(
            publish=False,
            status="landing",
            download_type="landing",
            reasons=[],
            persist=True,
        )

    monkeypatch.setattr("app.pipeline.extract_release", fake_extract)
    monkeypatch.setattr("app.pipeline.evaluate", fake_evaluate)

    handle_job(session, job, deps)

    session.expire_all()
    assert session.get(AnalysisRow, analysis.id).status == "parsed"
    assert "demo.com" in captured["hosts"]
    assert "other.example" in captured["hosts"]


def test_analyze_site_failure_requeues_then_marks_failed(session, tmp_path):
    _app(session)
    analysis = _analysis(session, status="queued")
    job = _job(session, analysis)
    deps = _deps(tmp_path, pages={}, llm_responses=[])

    handle_job(session, job, deps)

    session.expire_all()
    analysis = session.get(AnalysisRow, analysis.id)
    assert analysis.status == "queued"
    assert analysis.error
    job = session.get(JobRow, job.id)
    assert job.status == "queued"
    assert job.attempts == 1

    job.attempts = MAX_ATTEMPTS - 1
    job.status = "running"
    session.commit()

    handle_job(session, session.get(JobRow, job.id), deps)

    session.expire_all()
    assert session.get(AnalysisRow, analysis.id).status == "failed"
    final_job = session.get(JobRow, job.id)
    assert final_job.status == "failed"
    assert final_job.attempts >= MAX_ATTEMPTS


# ---------------------------------------------------------------------------
# worker: runtime reload
# ---------------------------------------------------------------------------


def test_reload_if_needed_rebuilds_and_closes_old_crawler(monkeypatch):
    closed: list[bool] = []

    class OldCrawler:
        def close(self) -> None:
            closed.append(True)

    old_deps = SimpleNamespace(crawler=OldCrawler())
    new_deps = SimpleNamespace(crawler=SimpleNamespace())
    new_settings = replace(Settings.from_env(), max_jobs_per_minute=7)
    seen: dict = {}

    monkeypatch.setattr(worker_module, "get_runtime_version", lambda session: 5)
    monkeypatch.setattr(
        worker_module, "load_effective_settings", lambda session, env: new_settings
    )

    def fake_build(settings):
        seen["settings"] = settings
        return new_deps

    monkeypatch.setattr(worker_module, "build_deps", fake_build)

    old_limiter = worker_module.JobRateLimiter(3)
    deps, limiter, version = worker_module._reload_if_needed(
        object(), Settings.from_env(), old_deps, old_limiter, 4
    )

    assert deps is new_deps
    assert version == 5
    assert closed == [True]
    assert isinstance(limiter, worker_module.JobRateLimiter)
    assert limiter.max_per_window == 7
    assert limiter is not old_limiter
    assert seen["settings"] is new_settings


def test_reload_if_needed_keeps_old_deps_when_build_fails(monkeypatch):
    closed: list[bool] = []

    class OldCrawler:
        def close(self) -> None:
            closed.append(True)

    old_deps = SimpleNamespace(crawler=OldCrawler())
    old_limiter = worker_module.JobRateLimiter(3)
    new_settings = replace(Settings.from_env(), max_jobs_per_minute=7)

    monkeypatch.setattr(worker_module, "get_runtime_version", lambda session: 5)
    monkeypatch.setattr(
        worker_module, "load_effective_settings", lambda session, env: new_settings
    )

    def bad_build(settings):
        raise SystemExit("unsupported SEARCH_PROVIDER")

    monkeypatch.setattr(worker_module, "build_deps", bad_build)

    deps, limiter, version = worker_module._reload_if_needed(
        object(), Settings.from_env(), old_deps, old_limiter, 4
    )

    assert deps is old_deps
    assert limiter is old_limiter
    assert version == 5
    assert closed == []


def test_reload_if_needed_keeps_old_limiter_when_rate_limit_is_invalid(monkeypatch):
    class OldCrawler:
        def close(self) -> None:
            raise AssertionError("old crawler must not be closed on failure")

    old_deps = SimpleNamespace(crawler=OldCrawler())
    old_limiter = worker_module.JobRateLimiter(3)
    new_settings = replace(Settings.from_env(), max_jobs_per_minute=0)
    built: list[object] = []

    monkeypatch.setattr(worker_module, "get_runtime_version", lambda session: 5)
    monkeypatch.setattr(
        worker_module, "load_effective_settings", lambda session, env: new_settings
    )
    monkeypatch.setattr(
        worker_module, "build_deps", lambda settings: built.append(settings)
    )

    deps, limiter, version = worker_module._reload_if_needed(
        object(), Settings.from_env(), old_deps, old_limiter, 4
    )

    assert deps is old_deps
    assert limiter is old_limiter
    assert version == 5
    assert built == []


def test_reload_if_needed_is_noop_when_version_unchanged(monkeypatch):
    called: list = []
    monkeypatch.setattr(worker_module, "get_runtime_version", lambda session: 3)
    monkeypatch.setattr(
        worker_module, "build_deps", lambda settings: called.append(settings)
    )
    old_deps = SimpleNamespace(crawler=SimpleNamespace())
    limiter = worker_module.JobRateLimiter(2)

    deps, got_limiter, version = worker_module._reload_if_needed(
        object(), Settings.from_env(), old_deps, limiter, 3
    )

    assert deps is old_deps
    assert got_limiter is limiter
    assert version == 3
    assert called == []


def test_initial_state_uses_persisted_runtime_settings(session, monkeypatch):
    session.add(
        RuntimeSettingsRow(
            id=1,
            data={"llm_model": "db-model", "max_jobs_per_minute": 9},
            version=3,
            updated_by="test",
        )
    )
    session.commit()
    captured: dict = {}
    new_deps = SimpleNamespace(crawler=SimpleNamespace())

    def fake_build(settings):
        captured["settings"] = settings
        return new_deps

    monkeypatch.setattr(worker_module, "build_deps", fake_build)
    env = replace(Settings.from_env(), llm_model="env-model", max_jobs_per_minute=11)

    deps, limiter, version = worker_module._initial_state(session, env)

    assert deps is new_deps
    assert captured["settings"].llm_model == "db-model"
    assert limiter.max_per_window == 9
    assert version == 3


# ---------------------------------------------------------------------------
# management endpoints
# ---------------------------------------------------------------------------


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
    monkeypatch.setenv(
        "SIGNING_KEY_B64", base64.b64encode(bytes([7]) * 32).decode("ascii")
    )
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


def test_analyses_endpoints_require_session(managed):
    client, _ = managed
    assert client.get(ANALYSES_URL).status_code == 401
    assert client.get(f"{ANALYSES_URL}/{'0' * 32}").status_code == 401
    assert (
        client.post(ANALYSES_URL, json={"target_type": "app", "app_key": "demo"}).status_code
        == 401
    )


def test_create_get_and_list_analysis(managed):
    client, engine = managed
    csrf = _login(client)
    with Session(engine) as db:
        _app(db)

    created = client.post(
        ANALYSES_URL,
        json={"target_type": "app", "app_key": "demo"},
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 200
    body = created.json()
    assert set(body) == {"id", "status"}
    assert body["status"] == "queued"
    analysis_id = body["id"]

    detail = client.get(f"{ANALYSES_URL}/{analysis_id}")
    assert detail.status_code == 200
    item = detail.json()
    assert set(item) == {
        "id",
        "target_type",
        "app_key",
        "url",
        "status",
        "adopted_mode",
        "result",
        "error",
        "job_id",
        "created_at",
    }
    assert item["id"] == analysis_id
    assert item["job_id"] is not None
    assert item["target_type"] == "app"
    assert item["app_key"] == "demo"
    assert item["url"] == "https://demo.com/"
    assert item["status"] == "queued"
    assert item["result"] == {}

    listed = client.get(ANALYSES_URL).json()["items"]
    assert [row["id"] for row in listed] == [analysis_id]

    assert client.get(f"{ANALYSES_URL}/{'0' * 32}").status_code == 404

    missing_app = client.post(
        ANALYSES_URL,
        json={"target_type": "app", "app_key": "missing"},
        headers={"X-CSRF-Token": csrf},
    )
    assert missing_app.status_code == 400

    without_csrf = client.post(
        ANALYSES_URL, json={"target_type": "app", "app_key": "demo"}
    )
    assert without_csrf.status_code == 403


def test_adopt_uses_runtime_hits_setting(managed, monkeypatch):
    client, engine = managed
    csrf = _login(client)
    captured: dict = {}

    def fake_evaluate(candidate, previous, hosts, required_hits, hits, **kwargs):
        captured["required_hits"] = required_hits
        captured["hits"] = hits
        return GateOutcome(
            publish=False,
            status="landing",
            download_type="landing",
            reasons=[],
            persist=True,
        )

    monkeypatch.setattr(analysis_service, "evaluate", fake_evaluate)
    with Session(engine) as db:
        row = db.get(RuntimeSettingsRow, 1)
        assert row is not None
        row.data = {**(row.data or {}), "consecutive_hits_required": 4}
        row.version = 1
        db.commit()
        _app(db)
        analysis = _analysis(db, status="parsed", result=CANDIDATE)
        analysis_id = analysis.id

    adopted = client.post(
        f"{ANALYSES_URL}/{analysis_id}/adopt",
        json={"mode": "manual_verify", "note": "checked", "allow_host": False},
        headers={"X-CSRF-Token": csrf},
    )
    assert adopted.status_code == 200
    assert adopted.json()["status"] == "adopted"
    assert captured == {"required_hits": 4, "hits": 4}


def test_adopt_and_reject_map_service_results(managed, monkeypatch):
    client, engine = managed
    csrf = _login(client)
    monkeypatch.setattr(
        analysis_service,
        "evaluate",
        lambda *args, **kwargs: GateOutcome(
            publish=False,
            status="landing",
            download_type="landing",
            reasons=[],
            persist=True,
        ),
    )
    with Session(engine) as db:
        _app(db)
        adoptable = _analysis(db, status="parsed", result=CANDIDATE)
        rejectable = _analysis(db, status="parsed", result=CANDIDATE)
        already_adopted = _analysis(db, status="adopted", result=CANDIDATE)
        queued = _analysis(db, status="queued", result=CANDIDATE)
        adoptable_id = adoptable.id
        rejectable_id = rejectable.id
        already_adopted_id = already_adopted.id
        queued_id = queued.id

    adopted = client.post(
        f"{ANALYSES_URL}/{adoptable_id}/adopt",
        json={"mode": "save", "note": "", "allow_host": False},
        headers={"X-CSRF-Token": csrf},
    )
    assert adopted.status_code == 200
    assert adopted.json() == {
        "app_key": "demo",
        "status": "saved",
        "adopted_mode": "save",
        "catalog_version": None,
    }

    rejected = client.post(
        f"{ANALYSES_URL}/{rejectable_id}/reject",
        json={"note": "spoofed"},
        headers={"X-CSRF-Token": csrf},
    )
    assert rejected.status_code == 200
    assert rejected.json() == {"ok": True}

    with Session(engine) as db:
        assert db.get(AnalysisRow, rejectable_id).status == "rejected"

    not_parsed = client.post(
        f"{ANALYSES_URL}/{queued_id}/adopt",
        json={"mode": "publish", "note": "", "allow_host": False},
        headers={"X-CSRF-Token": csrf},
    )
    assert not_parsed.status_code == 400

    late_reject = client.post(
        f"{ANALYSES_URL}/{already_adopted_id}/reject",
        json={"note": "late"},
        headers={"X-CSRF-Token": csrf},
    )
    assert late_reject.status_code == 409
