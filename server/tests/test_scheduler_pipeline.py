import base64
import random
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.config import Settings
from app.crawl import FakeCrawler, Link, Page, RobotsDisallowed
from app.db import init_db
from app.jobs import backoff_seconds, enqueue
from app.llm import FakeLlm
from app.models import AppRow, JobRow, OverrideRow, ReleaseRow
from app.pipeline import Deps, handle_job, run_once
from app.publish import LocalStorage
from app.scheduler import compute_next_run, enqueue_expire, schedule_due
from app.search import FakeSearch, SearchHit
from app.sign import derive_test_key
from app.urlguard import HeadInfo, UrlRejected
from app.binary_meta import InstallerMeta
from app.worker import JobRateLimiter, build_deps


@pytest.fixture
def session():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    with Session(engine) as db:
        yield db


def _app(key: str, site: str | None) -> AppRow:
    return AppRow(
        key=key,
        display_name="Demo App",
        aliases=["Demo"],
        publisher_names=["Demo Inc."],
        product_names=["Demo App"],
        exe_names=["demo.exe"],
        official_site=site,
        official_hosts=["demo.com"],
        status="landing" if site else "unresolved",
        tier="normal",
        next_run_at=datetime.now(UTC),
        fail_streak=0,
    )


def _deps(tmp_path, *, search=None, crawler=None) -> Deps:
    deps = Deps(
        search=search or FakeSearch(),
        crawler=crawler or FakeCrawler({}),
        llm=FakeLlm([]),
        storage=LocalStorage(tmp_path, keep=5),
        signing_key=derive_test_key(),
        key_id="test-2026-11",
        evidence_dir=tmp_path / "evidence",
    )
    deps.validate_url = lambda url, hosts: url
    return deps


class RobotsCrawler:
    def fetch(self, url):
        raise RobotsDisallowed(f"robots.txt disallows {url}")


def test_run_once_claims_and_handles_one_queued_job(session, tmp_path):
    session.add(_app("demo/app", "https://demo.com/"))
    session.commit()
    job_id = enqueue(session, "publish", "demo/app")

    assert run_once(session, _deps(tmp_path)) is True
    job = session.get(JobRow, job_id)
    assert job.status == "done"
    assert run_once(session, _deps(tmp_path)) is False


def test_run_once_returns_false_when_queue_empty(session, tmp_path):
    assert run_once(session, _deps(tmp_path)) is False


def test_rejected_discovered_site_is_not_persisted(session, tmp_path):
    session.add(_app("demo/app", None))
    session.commit()
    search = FakeSearch(
        {"Demo App 官网": [SearchHit("https://demo.com/", "Demo App 官网", "下载")]}
    )
    deps = _deps(tmp_path, search=search)

    def _reject(url, hosts):
        raise UrlRejected("blocked")

    deps.validate_url = _reject
    job_id = enqueue(session, "discover_site", "demo/app")
    handle_job(session, session.get(JobRow, job_id), deps)

    app = session.get(AppRow, "demo/app")
    assert app.status == "unresolved"
    assert not app.official_site
    assert not app.download_page
    assert app.last_run_at is not None
    assert session.get(JobRow, job_id).status == "done"


def test_robots_disallowed_completes_job_without_fail_streak(session, tmp_path):
    session.add(_app("demo/app", "https://demo.com/"))
    session.commit()
    deps = _deps(tmp_path, crawler=RobotsCrawler())
    job_id = enqueue(session, "refresh_app", "demo/app")

    handle_job(session, session.get(JobRow, job_id), deps)

    job = session.get(JobRow, job_id)
    assert job.status == "done"
    assert job.error is None
    app = session.get(AppRow, "demo/app")
    assert app.fail_streak == 0
    assert app.status == "landing"


def test_unknown_job_type_takes_failure_path(session, tmp_path):
    job_id = enqueue(session, "bogus_job", "demo/app")

    handle_job(session, session.get(JobRow, job_id), _deps(tmp_path))

    job = session.get(JobRow, job_id)
    assert job.status == "queued"
    assert "unknown job type: bogus_job" in job.error


def test_expire_stale_marks_only_old_active_and_landing_apps(session, tmp_path):
    now = datetime.now(UTC)
    old_active = _app("old/active", "https://old-active.com/")
    old_active.status = "active"
    old_active.last_run_at = now - timedelta(days=8)
    old_landing = _app("old/landing", "https://old-landing.com/")
    old_landing.last_run_at = now - timedelta(days=8)
    recent = _app("recent/app", "https://recent.com/")
    recent.last_run_at = now - timedelta(days=1)
    old_unresolved = _app("old/unresolved", None)
    old_unresolved.last_run_at = now - timedelta(days=8)
    session.add_all([old_active, old_landing, recent, old_unresolved])
    session.commit()

    job_id = enqueue(session, "expire_stale", "catalog")
    handle_job(session, session.get(JobRow, job_id), _deps(tmp_path))
    session.expire_all()

    assert session.get(AppRow, "old/active").status == "stale"
    assert session.get(AppRow, "old/landing").status == "stale"
    assert session.get(AppRow, "recent/app").status == "landing"
    assert session.get(AppRow, "old/unresolved").status == "unresolved"
    assert session.get(JobRow, job_id).status == "done"
    for key in ("old/active", "old/landing"):
        assert session.get(AppRow, key).next_run_at.replace(tzinfo=UTC) > now


def test_enqueue_expire_is_idempotent(session):
    assert enqueue_expire(session) is not None
    assert enqueue_expire(session) is None


class ExplodingSearch:
    def search(self, query, limit=10):
        raise AssertionError("override official_site should skip discovery")


def test_refresh_uses_override_site_without_discovery(session, tmp_path):
    app = _app("demo/app", None)
    app.official_hosts = ["override.com"]
    session.add(app)
    session.add(
        OverrideRow(key="demo/app", patch={"official_site": "https://override.com/"}, note="manual")
    )
    session.commit()

    page = Page(url="https://override.com/", html="", text="Demo App 官网", links=[])
    deps = _deps(tmp_path, search=ExplodingSearch(), crawler=FakeCrawler({page.url: page}))
    deps.llm = FakeLlm(
        [
            {
                "version": "1.0",
                "download_url": None,
                "confidence": 0.9,
                "evidence_quote": "1.0",
            }
        ]
    )
    job_id = enqueue(session, "refresh_app", "demo/app")

    handle_job(session, session.get(JobRow, job_id), deps)

    assert session.get(JobRow, job_id).status == "done"
    release = session.query(ReleaseRow).one()
    assert release.source_url == "https://override.com/"
    assert session.get(AppRow, "demo/app").status == "landing"


def test_override_status_takes_priority_over_gate_status(session, tmp_path):
    session.add(_app("demo/app", "https://demo.com/"))
    session.add(OverrideRow(key="demo/app", patch={"status": "stale"}, note="manual"))
    session.commit()

    page = Page(url="https://demo.com/", html="", text="Demo App 官网", links=[])
    deps = _deps(tmp_path, crawler=FakeCrawler({page.url: page}))
    deps.llm = FakeLlm(
        [
            {
                "version": "1.0",
                "download_url": None,
                "confidence": 0.9,
                "evidence_quote": "1.0",
            }
        ]
    )
    deps.required_hits = 1
    job_id = enqueue(session, "refresh_app", "demo/app")

    handle_job(session, session.get(JobRow, job_id), deps)

    assert session.get(AppRow, "demo/app").status == "stale"


def test_compute_next_run_uses_tier_ttl_with_jitter():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    rng = random.Random(0)
    for tier, base in (("hot", 12 * 3600), ("normal", 24 * 3600)):
        delta = (compute_next_run(now, "active", tier, 0, rng) - now).total_seconds()
        assert base * 0.9 <= delta <= base * 1.1
    stale = (compute_next_run(now, "stale", "hot", 0, rng) - now).total_seconds()
    assert 7 * 24 * 3600 * 0.9 <= stale <= 7 * 24 * 3600 * 1.1


def test_compute_next_run_backs_off_after_failures():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    for fail_streak in (1, 2, 3):
        expected = backoff_seconds(fail_streak - 1)
        assert compute_next_run(
            now, "active", "hot", fail_streak, random.Random(0)
        ) == now + timedelta(seconds=expected)


def test_schedule_due_enqueues_and_advances(session):
    now = datetime.now(UTC)
    due = now - timedelta(minutes=1)
    session.add(_app("a/discover", None))
    session.add(_app("b/extract", "https://b.com/"))
    session.add(_app("c/dedup", None))
    for row in session.query(AppRow):
        row.next_run_at = due
    session.commit()
    enqueue(session, "discover_site", "c/dedup")

    count = schedule_due(session, now=now)

    assert count == 2
    jobs = session.query(JobRow).all()
    assert {(j.key, j.type) for j in jobs} == {
        ("a/discover", "discover_site"),
        ("b/extract", "extract_release"),
        ("c/dedup", "discover_site"),
    }
    assert all(app.next_run_at.replace(tzinfo=UTC) > now for app in session.query(AppRow))


def test_job_rate_limiter_sleeps_when_window_is_full():
    now = [0.0]
    sleeps: list[float] = []

    def clock():
        return now[0]

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    limiter = JobRateLimiter(2, clock=clock, sleep=sleep)
    limiter.acquire()
    limiter.acquire()
    assert sleeps == []
    limiter.acquire()
    assert sleeps == [60.0]


def test_job_rate_limiter_rejects_invalid_limit():
    with pytest.raises(ValueError):
        JobRateLimiter(0)


def test_build_deps_requires_signing_key(monkeypatch):
    monkeypatch.delenv("SIGNING_KEY_B64", raising=False)
    with pytest.raises(SystemExit):
        build_deps(Settings.from_env())


def test_build_deps_auto_without_keys_keeps_worker_alive(monkeypatch, tmp_path):
    key = base64.b64encode(bytes(range(32))).decode()
    monkeypatch.setenv("SIGNING_KEY_B64", key)
    monkeypatch.setenv("SEARCH_PROVIDER", "auto")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("SEARCH_API_KEY", "")
    monkeypatch.setenv("EVIDENCE_DIR", str(tmp_path))
    monkeypatch.setenv("STORAGE_ROOT", str(tmp_path))

    deps = build_deps(Settings.from_env())

    assert deps.search.search("query") == []


def test_versionless_installer_probes_binary_version(session, tmp_path):
    session.add(_app("demo/app", "https://demo.com/"))
    session.add(
        ReleaseRow(
            key="demo/app",
            version=None,
            source_url="https://demo.com/",
            consecutive_hits=1,
            published=False,
        )
    )
    session.commit()

    home = Page(
        url="https://demo.com/",
        html="<html>Demo Download</html>",
        text="Demo",
        links=[Link(href="https://demo.com/download", text="Download")],
    )
    download = Page(
        url="https://demo.com/download",
        html="<html>Demo setup.exe</html>",
        text="Demo",
        links=[Link(href="https://demo.com/setup.exe", text="setup.exe")],
    )
    deps = _deps(
        tmp_path,
        crawler=FakeCrawler({home.url: home, download.url: download}),
    )
    deps.llm = FakeLlm(
        [
            {"download_page_url": "https://demo.com/download"},
            {
                "version": None,
                "download_url": "https://demo.com/setup.exe",
                "kind": None,
                "confidence": 0.9,
                "evidence_quote": "Demo",
            },
        ]
    )
    deps.head_check = lambda url, hosts, **kw: HeadInfo(
        content_type="application/octet-stream",
        content_length=321,
        final_url=url,
    )
    deps.binary_probe = lambda url, hosts, max_bytes: InstallerMeta(
        version="4.2.1",
        product_name="Demo",
        company="Demo Inc.",
        kind="exe",
        sha256="c" * 64,
        size=321,
        final_url=url,
        content_type="application/octet-stream",
        source="pe",
    )
    job_id = enqueue(session, "refresh_app", "demo/app")
    handle_job(session, session.get(JobRow, job_id), deps)

    session.expire_all()
    release = session.query(ReleaseRow).order_by(ReleaseRow.id.desc()).first()
    assert release.version == "4.2.1"
    assert release.published is True
    assert release.download["type"] == "direct"
    assert release.download["sha256"] == "c" * 64
    assert release.download["size"] == 321
    assert session.get(AppRow, "demo/app").status == "active"
