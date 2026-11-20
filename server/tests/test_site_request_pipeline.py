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
