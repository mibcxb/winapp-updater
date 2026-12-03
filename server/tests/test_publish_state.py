import json
from datetime import UTC, datetime
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.crawl import FakeCrawler, Page
from app.db import init_db
from app.jobs import enqueue
from app.llm import FakeLlm
from app.models import AppRow, JobRow, ReleaseRow
from app.pipeline import Deps, handle_job
from app.publish import LocalStorage
from app.search import FakeSearch
from app.sign import derive_test_key


def _session() -> Session:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    return Session(engine)


def _app(
    session: Session,
    key: str,
    *,
    site: str = "https://demo.com/",
    hosts: list[str] | None = None,
    status: str = "landing",
) -> AppRow:
    row = AppRow(
        key=key,
        display_name=key,
        aliases=[],
        publisher_names=["Demo Inc."],
        product_names=[key],
        exe_names=[],
        official_site=site,
        official_hosts=hosts if hosts is not None else ["demo.com"],
        status=status,
        tier="normal",
        next_run_at=datetime.now(UTC),
        fail_streak=0,
    )
    session.add(row)
    session.commit()
    return row


def _page(url: str = "https://demo.com/", text: str = "Demo App 官网") -> Page:
    return Page(url=url, html="", text=text, links=[])


def _head(content_type: str):
    return SimpleNamespace(
        content_type=content_type, content_length=100, final_url="https://demo.com/a.exe"
    )


def _deps(
    tmp_path,
    llm: FakeLlm,
    pages: dict[str, Page],
    *,
    required_hits: int = 2,
    head=None,
) -> Deps:
    deps = Deps(
        search=FakeSearch(),
        crawler=FakeCrawler(pages),
        llm=llm,
        storage=LocalStorage(tmp_path, keep=5),
        signing_key=derive_test_key(),
        key_id="test-2026-11",
        required_hits=required_hits,
        evidence_dir=tmp_path / "evidence",
    )
    deps.validate_url = lambda url, hosts: url
    deps.head_check = head or (lambda url, hosts, **kw: _head("application/octet-stream"))
    return deps


def _run(session: Session, deps: Deps, key: str, job_type: str = "refresh_app") -> None:
    job_id = enqueue(session, job_type, key)
    assert job_id is not None
    handle_job(session, session.get(JobRow, job_id), deps)


def _catalog_entries(tmp_path) -> dict[str, dict]:
    apps: dict[str, dict] = {}
    current = tmp_path / "current"
    for path in sorted(current.glob("shard-*.json")):
        for app in json.loads(path.read_text(encoding="utf-8"))["apps"]:
            apps[app["key"]] = app
    return apps


def _extract(version: str, *, quote: str | None = None, download_url: str | None = None) -> dict:
    return {
        "version": version,
        "download_url": download_url,
        "confidence": 0.9,
        "evidence_quote": version if quote is None else quote,
    }


def test_regression_keeps_last_published_version_and_marks_stale(tmp_path):
    session = _session()
    _app(session, "demo/app")
    llm = FakeLlm(
        [
            _extract("3.0"),
            _extract("3.0"),
            _extract("2.0"),
            _extract("2.0"),
        ]
    )
    deps = _deps(tmp_path, llm, {"https://demo.com/": _page()})

    _run(session, deps, "demo/app")
    _run(session, deps, "demo/app")
    published = session.query(ReleaseRow).filter_by(version="3.0").one()
    assert published.published is True

    _run(session, deps, "demo/app")
    _run(session, deps, "demo/app")
    session.expire_all()

    app = session.get(AppRow, "demo/app")
    assert app.status == "stale"
    assert session.query(ReleaseRow).filter_by(version="2.0").count() == 0

    _run(session, deps, "catalog", "publish")
    entries = _catalog_entries(tmp_path)
    assert entries["demo/app"]["latest"]["version"] == "3.0"
    assert entries["demo/app"]["status"] == "stale"


def test_pending_release_of_one_app_does_not_leak_into_another_publish(tmp_path):
    session = _session()
    _app(session, "a/app", site="https://a.com/", hosts=["a.com"])
    _app(session, "b/app", site="https://b.com/", hosts=["b.com"])
    pages = {"https://a.com/": _page("https://a.com/"), "https://b.com/": _page("https://b.com/")}
    llm = FakeLlm([_extract("1.0"), _extract("2.0"), _extract("2.0")])
    deps = _deps(tmp_path, llm, pages)

    _run(session, deps, "a/app")
    _run(session, deps, "b/app")
    _run(session, deps, "b/app")
    session.expire_all()

    pending = session.query(ReleaseRow).filter_by(key="a/app").one()
    assert pending.published is False
    entries = _catalog_entries(tmp_path)
    assert "a/app" not in entries
    assert entries["b/app"]["latest"]["version"] == "2.0"


def test_failed_gate_observation_does_not_count_as_a_hit(tmp_path):
    session = _session()
    _app(session, "demo/app")
    llm = FakeLlm(
        [
            _extract("4.0", quote=""),
            _extract("4.0"),
            _extract("4.0"),
        ]
    )
    deps = _deps(tmp_path, llm, {"https://demo.com/": _page()})

    _run(session, deps, "demo/app")
    _run(session, deps, "demo/app")
    rows = session.query(ReleaseRow).all()
    assert len(rows) == 1
    assert rows[0].consecutive_hits == 1
    assert rows[0].published is False

    _run(session, deps, "demo/app")
    session.expire_all()
    rows = session.query(ReleaseRow).all()
    assert len(rows) == 1
    assert rows[0].consecutive_hits == 2
    assert rows[0].published is True


def test_publish_failure_leaves_release_unpublished(tmp_path, monkeypatch):
    session = _session()
    _app(session, "demo/app")
    llm = FakeLlm([_extract("4.0"), _extract("4.0")])
    deps = _deps(tmp_path, llm, {"https://demo.com/": _page()})

    from app import pipeline

    def boom(*args, **kwargs):
        raise RuntimeError("storage down")

    monkeypatch.setattr(pipeline, "publish_catalog", boom)

    _run(session, deps, "demo/app")
    _run(session, deps, "demo/app")

    session.expire_all()
    rows = session.query(ReleaseRow).all()
    assert rows[0].published is False
    job = session.query(JobRow).order_by(JobRow.id.desc()).first()
    assert job is not None
    assert job.attempts == 1
    assert "storage down" in (job.error or "")


def test_stale_app_with_published_release_stays_in_catalog(tmp_path):
    session = _session()
    _app(session, "demo/app")
    deps = _deps(
        tmp_path, FakeLlm([_extract("3.0"), _extract("3.0")]), {"https://demo.com/": _page()}
    )
    _run(session, deps, "demo/app")
    _run(session, deps, "demo/app")

    job_id = enqueue(session, "refresh_app", "demo/app")
    assert job_id is not None
    for _ in range(5):
        handle_job(session, session.get(JobRow, job_id), deps)
        session.expire_all()

    app = session.get(AppRow, "demo/app")
    assert app.status == "stale"
    assert app.fail_streak == 5

    _run(session, deps, "catalog", "publish")
    entries = _catalog_entries(tmp_path)
    assert entries["demo/app"]["latest"]["version"] == "3.0"
    assert entries["demo/app"]["status"] == "stale"


def test_hash_release_backfills_missing_hash_and_publishes(tmp_path):
    from app.extract import Candidate
    from app.releases import upsert_release

    session = _session()
    _app(session, "demo/app", status="active")
    release = upsert_release(
        session,
        "demo/app",
        Candidate(
            version="2.0",
            release_date=None,
            download_url="https://demo.com/a.exe",
            arch="x64",
            kind="exe",
            size=100,
            confidence=0.9,
            source_url="https://demo.com/",
            evidence_quote="2.0",
        ),
    )
    release.published = True
    session.commit()

    deps = _deps(tmp_path, FakeLlm([]), {}, required_hits=1)
    deps.hash_check = lambda url, hosts, **kw: SimpleNamespace(sha256="c" * 64, size=1234)
    deps.trust_download_hash = True

    job_id = enqueue(session, "hash_release", "demo/app")
    handle_job(session, session.get(JobRow, job_id), deps)

    session.expire_all()
    release = session.query(ReleaseRow).one()
    assert release.download["sha256"] == "c" * 64
    assert release.download["size"] == 1234
    entries = _catalog_entries(tmp_path)
    assert entries["demo/app"]["download"]["sha256"] == "c" * 64
    assert entries["demo/app"]["download"]["size"] == 1234


def test_g4_landing_demotes_recorded_version_on_hit_update(tmp_path):
    session = _session()
    _app(session, "demo/app", status="active")
    url = "https://demo.com/files/demo-5.0.exe"
    page = _page(text=f"最新版本 5.0 {url}")
    heads = iter([_head("application/octet-stream"), _head("text/html")])
    deps = _deps(
        tmp_path,
        FakeLlm([_extract("5.0", download_url=url), _extract("5.0", download_url=url)]),
        {page.url: page},
        required_hits=1,
        head=lambda _url, _hosts, **kw: next(heads),
    )

    _run(session, deps, "demo/app")
    _run(session, deps, "demo/app")
    session.expire_all()

    rows = session.query(ReleaseRow).all()
    assert len(rows) == 1
    assert rows[0].consecutive_hits == 2
    assert rows[0].published is True
    assert rows[0].download["type"] == "landing"

    entries = _catalog_entries(tmp_path)
    assert entries["demo/app"]["latest"]["version"] == "5.0"
    assert entries["demo/app"]["download"]["type"] == "landing"
