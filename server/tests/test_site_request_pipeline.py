from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.crawl import FakeCrawler, Link, Page
from app.db import init_db
from app.jobs import enqueue
from app.llm import FakeLlm
from app.models import AppRow, EvidenceRow, JobRow, SiteRequestRow
from app.pipeline import Deps, handle_job
from app.publish import LocalStorage
from app.sign import derive_test_key
from app.site_requests import should_auto_approve


def make_session():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    return Session(engine)


def make_request(session):
    request = SiteRequestRow(
        id="a" * 32,
        display_name="New App",
        publisher="New Inc.",
        product_name="New App",
        url="https://new.example/",
        status="pending",
        submitter_hash="b" * 32,
    )
    session.add(request)
    session.commit()
    return request


def make_deps(tmp_path, pages):
    deps = Deps(
        search=object(),
        crawler=FakeCrawler({}),
        llm=FakeLlm(
            [
                {"download_page_url": "https://new.example/download"},
                {
                    "version": "2.0",
                    "download_url": None,
                    "confidence": 0.9,
                    "evidence_quote": "最新版本 2.0",
                },
            ]
        ),
        storage=LocalStorage(tmp_path, keep=5),
        signing_key=derive_test_key(),
        key_id="test-2026-11",
        evidence_dir=tmp_path / "evidence",
        quarantine_factory=lambda hosts: FakeCrawler(pages),
    )
    deps.validate_url = lambda url, hosts: url
    return deps


def test_parse_site_request_stores_result_without_creating_app(tmp_path):
    session = make_session()
    request = make_request(session)
    home = Page(
        url="https://new.example/",
        html="<html>New App 最新版本 2.0</html>",
        text="New App 最新版本 2.0",
        links=[Link(href="https://new.example/download", text="下载")],
    )
    download = Page(
        url="https://new.example/download",
        html="<html>最新版本 2.0</html>",
        text="最新版本 2.0",
        links=[],
    )
    deps = make_deps(tmp_path, {home.url: home, download.url: download})
    job_id = enqueue(session, "parse_site_request", f"site-request/{request.id}")
    handle_job(session, session.get(JobRow, job_id), deps)

    session.expire_all()
    request = session.get(SiteRequestRow, "a" * 32)
    assert request.status == "parsed"
    assert request.result["version"] == "2.0"
    assert request.result["source_url"] == "https://new.example/download"
    assert session.query(AppRow).count() == 0
    evidence = session.query(EvidenceRow).all()
    assert {"html", "llm"} <= {row.kind for row in evidence}
    assert all(Path(row.path).exists() for row in evidence)


def test_parse_site_request_failure_is_recorded_without_app(tmp_path):
    session = make_session()
    request = make_request(session)
    deps = make_deps(tmp_path, {})
    job_id = enqueue(session, "parse_site_request", f"site-request/{request.id}")
    handle_job(session, session.get(JobRow, job_id), deps)

    session.expire_all()
    request = session.get(SiteRequestRow, "a" * 32)
    assert request.status == "failed"
    assert request.error
    assert session.get(JobRow, job_id).status == "done"
    assert session.query(AppRow).count() == 0


def _github_request(session, *, display_name="Demo", product_name="Demo"):
    request = SiteRequestRow(
        id="c" * 32,
        display_name=display_name,
        publisher="Demo Org",
        product_name=product_name,
        url="https://github.com/demo/demo",
        status="parsed",
        submitter_hash="d" * 32,
    )
    session.add(request)
    session.commit()
    return request


def _github_result(**overrides):
    result = {
        "version": "2.0",
        "source_url": "https://github.com/demo/demo",
        "download_url": "https://github.com/demo/demo/releases/download/v2.0/demo.exe",
        "kind": "exe",
        "confidence": 0.9,
        "evidence_quote": "Demo 2.0",
    }
    result.update(overrides)
    return result


def test_should_auto_approve_github_release():
    session = make_session()
    row = _github_request(session)
    assert should_auto_approve(row, _github_result()) is True


def test_should_not_auto_approve_when_name_does_not_match():
    session = make_session()
    row = _github_request(session, display_name="Other Tool", product_name="Other Tool")
    assert should_auto_approve(row, _github_result()) is False


def test_should_not_auto_approve_non_github_source():
    session = make_session()
    row = _github_request(session)
    result = _github_result(source_url="https://demo.example/download")
    assert should_auto_approve(row, result) is False


def test_should_not_auto_approve_without_release_asset():
    session = make_session()
    row = _github_request(session)
    result = _github_result(
        download_url="https://github.com/demo/demo",
        kind=None,
    )
    assert should_auto_approve(row, result) is False


def test_parse_auto_approves_github_release(tmp_path, monkeypatch):
    monkeypatch.setattr("app.api.validate_url", lambda url, hosts: url)
    session = make_session()
    request = SiteRequestRow(
        id="e" * 32,
        display_name="Demo",
        publisher="Demo Org",
        product_name="Demo",
        url="https://github.com/demo/demo",
        status="pending",
        submitter_hash="f" * 32,
    )
    session.add(request)
    session.commit()

    home = Page(
        url="https://github.com/demo/demo",
        html="<html>Demo latest 2.0</html>",
        text="Demo latest 2.0",
        links=[Link(href="https://github.com/demo/demo/releases", text="Download")],
    )
    releases = Page(
        url="https://github.com/demo/demo/releases",
        html="<html>Demo 2.0 demo.exe</html>",
        text="Demo 2.0",
        links=[
            Link(
                href="https://github.com/demo/demo/releases/download/v2.0/demo.exe",
                text="demo.exe",
            )
        ],
    )
    deps = make_deps(tmp_path, {home.url: home, releases.url: releases})
    deps.llm = FakeLlm(
        [
            {"download_page_url": "https://github.com/demo/demo/releases"},
            {
                "version": "2.0",
                "download_url": (
                    "https://github.com/demo/demo/releases/download/v2.0/demo.exe"
                ),
                "kind": "exe",
                "confidence": 0.9,
                "evidence_quote": "Demo 2.0",
            },
        ]
    )
    job_id = enqueue(session, "parse_site_request", f"site-request/{request.id}")
    handle_job(session, session.get(JobRow, job_id), deps)

    session.expire_all()
    request = session.get(SiteRequestRow, "e" * 32)
    assert request.status == "approved", request.result
    assert request.result["auto_approved"] is True

    apps = session.query(AppRow).all()
    assert len(apps) == 1
    app = apps[0]
    assert app.display_name == "Demo"
    assert set(app.official_hosts) == {
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
    assert (
        session.query(JobRow)
        .filter(JobRow.type == "refresh_app", JobRow.key == app.key)
        .count()
        == 1
    )
