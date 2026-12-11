import json
import os
from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import init_db
from app.extract import Candidate
from app.models import AppRow, OverrideRow, PublishRunRow, ReleaseRow
from app.publish import LocalStorage, entry_from_rows, publish_catalog
from app.releases import upsert_release
from app.sign import derive_test_key, verify_document
from app.site_pages import render_apps_page


def make_session():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    return Session(engine)


def seed_app(session, with_release=True):
    session.add(
        AppRow(
            key="demo/app",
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
            next_run_at=datetime.now(UTC),
            fail_streak=0,
        )
    )
    session.commit()
    if with_release:
        rel = upsert_release(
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
                source_url="https://demo.com/download",
                evidence_quote="2.0",
            ),
        )
        rel.consecutive_hits = 2
        rel.published = True
        session.commit()


def test_upsert_release_counts_consecutive_hits():
    session = make_session()
    seed_app(session, with_release=False)
    c = Candidate("2.0", None, None, None, None, None, 0.5, "https://demo.com/", "2.0")
    r1 = upsert_release(session, "demo/app", c)
    assert r1.consecutive_hits == 1
    r2 = upsert_release(session, "demo/app", c)
    assert r2.consecutive_hits == 2
    c2 = Candidate("3.0", None, None, None, None, None, 0.5, "https://demo.com/", "3.0")
    r3 = upsert_release(session, "demo/app", c2)
    assert r3.consecutive_hits == 1


def test_upsert_release_stores_head_size_and_hash():
    session = make_session()
    seed_app(session, with_release=False)
    c = Candidate(
        "2.0",
        None,
        "https://demo.com/a.exe",
        None,
        "exe",
        100,
        0.5,
        "https://demo.com/",
        "2.0",
    )
    rel = upsert_release(session, "demo/app", c, size=4096, sha256="a" * 64)
    assert rel.download["size"] == 4096
    assert rel.download["sha256"] == "a" * 64
    assert rel.download["url"] == "https://demo.com/a.exe"


def test_entry_from_rows_builds_schema_entry():
    session = make_session()
    seed_app(session)
    app = session.get(AppRow, "demo/app")
    release = session.query(ReleaseRow).one()
    entry = entry_from_rows(app, release, None)
    assert entry["key"] == "demo/app"
    assert entry["download"]["type"] == "direct"
    assert entry["latest"]["version"] == "2.0"
    assert entry["allowed_hosts"] == ["demo.com"]


def test_entry_from_rows_ignores_non_dict_latest_override():
    session = make_session()
    seed_app(session)
    app = session.get(AppRow, "demo/app")
    release = session.query(ReleaseRow).one()
    override = OverrideRow(
        key="demo/app",
        patch={"latest": "oops", "latest_version": "9.9"},
        note="legacy",
    )
    entry = entry_from_rows(app, release, override)
    assert isinstance(entry["latest"], dict)
    assert entry["latest"]["version"] == "9.9"
    assert entry["latest"]["confidence"] == 0.9


def test_entry_from_rows_does_not_stamp_current_time(monkeypatch):
    session = make_session()
    fixed = datetime(2026, 11, 18, 8, 0, tzinfo=UTC)
    app = AppRow(
        key="demo/app",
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
        fail_streak=0,
        updated_at=fixed,
    )
    session.add(app)
    session.commit()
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
            source_url="https://demo.com/download",
            evidence_quote="2.0",
        ),
    )
    release.published = True
    session.commit()

    landing = AppRow(
        key="demo/landing",
        display_name="Landing",
        aliases=[],
        publisher_names=["Demo Inc."],
        product_names=["Landing"],
        exe_names=[],
        official_site="https://demo.com/",
        official_hosts=["demo.com"],
        download_page="https://demo.com/",
        status="landing",
        tier="normal",
        fail_streak=0,
        updated_at=fixed,
    )
    session.add(landing)
    session.commit()

    monkeypatch.setattr("app.releases.utcnow", lambda: datetime(2030, 1, 1, tzinfo=UTC))
    entry = entry_from_rows(app, release, None)
    assert entry["updated_at"] == "2026-11-18T08:00:00Z"

    landing_entry = entry_from_rows(landing, None, None)
    assert landing_entry["updated_at"] == "2026-11-18T08:00:00Z"
    assert landing_entry["latest"]["verified_at"] == "2026-11-18T08:00:00Z"


def test_promote_replaces_current_without_stale_files(tmp_path):
    storage = LocalStorage(tmp_path, keep=5)
    storage.publish(
        {"index.json": b"v1", "shard-aa.json": b"one", "stale.txt": b"old"},
        "20261118T080000Z",
    )
    assert (tmp_path / "current" / "stale.txt").exists()

    storage.publish(
        {"index.json": b"v2", "shard-aa.json": b"two"},
        "20261118T090000Z",
    )
    assert (tmp_path / "current" / "index.json").read_bytes() == b"v2"
    assert not (tmp_path / "current" / "stale.txt").exists()
    if os.name != "nt":
        assert (tmp_path / "current").is_symlink()


def test_publish_writes_current_and_rollback(tmp_path):
    session = make_session()
    seed_app(session)
    storage = LocalStorage(tmp_path, keep=5)
    key = derive_test_key()
    v1 = publish_catalog(
        session, key, "test-2026-11", storage, now=datetime(2026, 11, 18, 8, 0, tzinfo=UTC)
    )
    index = json.loads((tmp_path / "current" / "index.json").read_text(encoding="utf-8"))
    assert verify_document(index, key.verify_key, {"test-2026-11"})
    assert index["stats"]["apps"] == 1
    v2 = publish_catalog(
        session,
        key,
        "test-2026-11",
        storage,
        now=datetime(2026, 11, 18, 9, 0, tzinfo=UTC),
        force=True,
    )
    assert v1 != v2
    storage.promote(v1)
    promoted = json.loads((tmp_path / "current" / "index.json").read_text(encoding="utf-8"))
    assert promoted["generated_at"].startswith("2026-11-18T08:00")


def test_release_retention_keeps_latest(tmp_path):
    storage = LocalStorage(tmp_path, keep=2)
    for i in range(4):
        storage.publish({"index.json": b"{}"}, f"v{i}")
    assert storage.list_releases() == ["v2", "v3"]


def test_publish_skips_unchanged_catalog(tmp_path):
    session = make_session()
    seed_app(session)
    storage = LocalStorage(tmp_path, keep=5)
    key = derive_test_key()

    first = publish_catalog(
        session,
        key,
        "test-2026-11",
        storage,
        now=datetime(2026, 11, 18, 8, 0, tzinfo=UTC),
    )
    second = publish_catalog(
        session,
        key,
        "test-2026-11",
        storage,
        now=datetime(2026, 11, 18, 9, 0, tzinfo=UTC),
    )
    assert second == first
    assert session.query(PublishRunRow).count() == 1
    assert storage.list_releases() == [first]

    session.get(AppRow, "demo/app").display_name = "Demo Renamed"
    session.commit()
    third = publish_catalog(
        session,
        key,
        "test-2026-11",
        storage,
        now=datetime(2026, 11, 18, 10, 0, tzinfo=UTC),
    )
    assert third != first
    assert session.query(PublishRunRow).count() == 2


def test_publish_skips_when_only_verification_time_changed(tmp_path):
    session = make_session()
    seed_app(session)
    storage = LocalStorage(tmp_path, keep=5)
    key = derive_test_key()
    first = publish_catalog(
        session,
        key,
        "test-2026-11",
        storage,
        now=datetime(2026, 11, 18, 8, 0, tzinfo=UTC),
    )

    release = session.query(ReleaseRow).one()
    release.verified_at = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
    app = session.get(AppRow, "demo/app")
    app.last_run_at = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
    session.commit()

    second = publish_catalog(
        session,
        key,
        "test-2026-11",
        storage,
        now=datetime(2026, 11, 18, 13, 0, tzinfo=UTC),
    )
    assert second == first
    assert session.query(PublishRunRow).count() == 1


def test_publish_skips_invalid_entries(tmp_path):
    session = make_session()
    seed_app(session)
    session.add(
        AppRow(
            key="bad/app",
            display_name="Bad",
            aliases=[],
            publisher_names=[],
            product_names=[],
            exe_names=[],
            official_site="",
            official_hosts=[],
            download_page=None,
            status="active",
            tier="normal",
            next_run_at=datetime.now(UTC),
            fail_streak=0,
        )
    )
    session.commit()

    publish_catalog(
        session,
        derive_test_key(),
        "test-2026-11",
        LocalStorage(tmp_path, keep=5),
        now=datetime(2026, 11, 18, 8, 0, tzinfo=UTC),
    )

    index = json.loads((tmp_path / "current" / "index.json").read_text(encoding="utf-8"))
    assert index["stats"]["apps"] == 1
    keys = [
        app["key"]
        for path in (tmp_path / "current").glob("shard-*.json")
        for app in json.loads(path.read_text(encoding="utf-8"))["apps"]
    ]
    assert keys == ["demo/app"]


def test_upsert_release_honors_explicit_download_type():
    session = make_session()
    seed_app(session, with_release=False)
    c = Candidate(
        "2.0", None, "https://demo.com/a.exe", None, None, None, 0.5, "https://demo.com/", "2.0"
    )
    rel = upsert_release(session, "demo/app", c, download_type="landing")
    assert rel.download["type"] == "landing"
    assert rel.download["url"] == "https://demo.com/a.exe"

    c2 = Candidate(
        "3.0", None, "https://demo.com/b.exe", None, None, None, 0.5, "https://demo.com/", "3.0"
    )
    rel2 = upsert_release(session, "demo/app", c2)
    assert rel2.download["type"] == "direct"


def test_render_apps_page_only_active_and_escapes():
    page = render_apps_page(
        [
            {
                "status": "active",
                "display_name": "A <script>",
                "key": "a/b",
                "match": {"publisher_names": ["P & Q"]},
                "latest": {"version": "1.0"},
                "official_site": "https://example.com/?a=1&b=2",
            },
            {
                "status": "landing",
                "display_name": "Landing App",
                "key": "landing/app",
                "match": {"publisher_names": ["Landing Inc."]},
                "latest": {"version": "2.0"},
                "official_site": "https://landing.example/",
            },
        ],
        datetime(2026, 12, 11, 8, 0, tzinfo=UTC),
    )
    assert "A &lt;script&gt;" in page
    assert "P &amp; Q" in page
    assert "https://example.com/?a=1&amp;b=2" in page
    assert "Landing App" not in page


def test_publish_writes_active_apps_page(tmp_path):
    session = make_session()
    seed_app(session)
    session.add(
        AppRow(
            key="demo/landing",
            display_name="Landing App",
            aliases=[],
            publisher_names=["Landing Inc."],
            product_names=["Landing App"],
            exe_names=[],
            official_site="https://landing.example/",
            official_hosts=["landing.example"],
            download_page="https://landing.example/",
            status="landing",
            tier="normal",
            fail_streak=0,
        )
    )
    session.commit()
    storage = LocalStorage(tmp_path, keep=5)
    publish_catalog(
        session,
        derive_test_key(),
        "test-2026-11",
        storage,
        now=datetime(2026, 12, 11, 8, 0, tzinfo=UTC),
    )

    page = (tmp_path / "apps" / "index.html").read_text(encoding="utf-8")
    assert "Demo" in page
    assert "demo/app" in page
    assert "Demo Inc." in page
    assert "2.0" in page
    assert "Landing App" not in page
    assert "1</strong>" in page


def test_publish_writes_empty_apps_page(tmp_path):
    session = make_session()
    session.add(
        AppRow(
            key="demo/landing",
            display_name="Landing App",
            aliases=[],
            publisher_names=["Landing Inc."],
            product_names=["Landing App"],
            exe_names=[],
            official_site="https://landing.example/",
            official_hosts=["landing.example"],
            download_page="https://landing.example/",
            status="landing",
            tier="normal",
            fail_streak=0,
        )
    )
    session.commit()
    publish_catalog(
        session,
        derive_test_key(),
        "test-2026-11",
        LocalStorage(tmp_path, keep=5),
        now=datetime(2026, 12, 11, 8, 0, tzinfo=UTC),
    )
    page = (tmp_path / "apps" / "index.html").read_text(encoding="utf-8")
    assert "No apps with active status yet." in page
    assert "0</strong>" in page
