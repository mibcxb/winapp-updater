import json
from datetime import UTC, datetime
from pathlib import Path

from jsonschema import Draft202012Validator
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.crawl import FakeCrawler, Link, Page
from app.db import init_db
from app.jobs import enqueue
from app.llm import FakeLlm
from app.models import AppRow, EvidenceRow, JobRow, OverrideRow, ReleaseRow
from app.pipeline import Deps, handle_job
from app.publish import LocalStorage
from app.search import FakeSearch, SearchHit
from app.sign import derive_test_key, verify_document

ROOT = Path(__file__).resolve().parents[2]


def test_full_pipeline_publishes_verified_catalog(tmp_path):
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    session = Session(engine)
    session.add(
        AppRow(
            key="demo/app",
            display_name="Demo App",
            aliases=["Demo"],
            publisher_names=["Demo Inc."],
            product_names=["Demo App"],
            exe_names=["demo.exe"],
            official_hosts=["demo.com"],
            status="unresolved",
            tier="normal",
            next_run_at=datetime.now(UTC),
            fail_streak=0,
        )
    )
    session.commit()

    home = Page(
        url="https://demo.com/",
        html="",
        text="Demo App 官网",
        links=[Link(href="https://demo.com/download", text="下载最新版本")],
    )
    download = Page(
        url="https://demo.com/download",
        html="",
        text="最新版本 3.1.0",
        links=[
            Link(
                href="https://demo.com/files/demo-3.1.0-x64.exe",
                text="Windows x64 下载",
            )
        ],
    )
    deps = Deps(
        search=FakeSearch(
            {"Demo App 官网": [SearchHit("https://demo.com/", "Demo App 官网", "下载")]}
        ),
        crawler=FakeCrawler({home.url: home, download.url: download}),
        llm=FakeLlm(
            [
                {"download_page_url": "https://demo.com/download"},
                {
                    "version": "3.1.0",
                    "download_url": "https://demo.com/files/demo-3.1.0-x64.exe",
                    "arch": "x64",
                    "file_kind": "exe",
                    "size_bytes": 1000,
                    "confidence": 0.95,
                    "evidence_quote": "最新版本 3.1.0",
                },
                {"download_page_url": "https://demo.com/download"},
                {
                    "version": "3.1.0",
                    "download_url": "https://demo.com/files/demo-3.1.0-x64.exe",
                    "arch": "x64",
                    "file_kind": "exe",
                    "size_bytes": 1000,
                    "confidence": 0.95,
                    "evidence_quote": "最新版本 3.1.0",
                },
            ]
        ),
        storage=LocalStorage(tmp_path, keep=5),
        signing_key=derive_test_key(),
        key_id="test-2026-11",
        threshold=0.60,
        evidence_dir=tmp_path / "evidence",
    )
    deps.head_check = lambda url, hosts, **kw: type(
        "H",
        (),
        {
            "content_type": "application/octet-stream",
            "content_length": 1000,
            "final_url": url,
        },
    )()
    deps.hash_check = lambda url, hosts, **kw: type(
        "H",
        (),
        {
            "sha256": "b" * 64,
            "size": 1000,
            "content_type": "application/octet-stream",
            "final_url": url,
        },
    )()
    deps.validate_url = lambda url, hosts: url

    for _ in range(2):
        job_id = enqueue(session, "extract_release", "demo/app")
        job = session.get(JobRow, job_id)
        handle_job(session, job, deps)

    release = session.query(ReleaseRow).one()
    assert release.consecutive_hits == 2
    assert release.download["sha256"] == "b" * 64
    assert release.download["size"] == 1000
    evidence = session.query(EvidenceRow).all()
    assert {"html", "llm"} <= {row.kind for row in evidence}
    assert all(Path(row.path).exists() for row in evidence)
    index = json.loads((tmp_path / "current" / "index.json").read_text(encoding="utf-8"))
    assert verify_document(index, deps.signing_key.verify_key, {"test-2026-11"})
    index_schema = json.loads(
        (ROOT / "shared/schema/catalog-index.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator(index_schema).validate(index)
    shard_files = sorted((tmp_path / "current").glob("shard-*.json"))
    assert len(shard_files) == 1
    shard = json.loads(shard_files[0].read_text(encoding="utf-8"))
    assert verify_document(shard, deps.signing_key.verify_key, {"test-2026-11"})
    assert shard["apps"][0]["key"] == "demo/app"
    assert shard["apps"][0]["download"]["type"] == "direct"
    assert shard["apps"][0]["download"]["sha256"] == "b" * 64
    assert shard["apps"][0]["download"]["size"] == 1000


def test_override_official_site_adopts_hosts_for_unresolved_app(tmp_path):
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    session = Session(engine)
    session.add(
        AppRow(
            key="new/app",
            display_name="New App",
            aliases=[],
            publisher_names=["New Inc."],
            product_names=["New App"],
            exe_names=[],
            official_hosts=[],
            status="unresolved",
            tier="normal",
            next_run_at=datetime.now(UTC),
            fail_streak=0,
        )
    )
    session.add(
        OverrideRow(
            key="new/app",
            patch={"official_site": "https://new.example/"},
            note="adopt official site",
        )
    )
    session.commit()

    home = Page(
        url="https://new.example/",
        html="",
        text="New App 官网",
        links=[Link(href="https://new.example/download", text="下载最新版本")],
    )
    download = Page(
        url="https://new.example/download",
        html="",
        text="最新版本 2.0.0",
        links=[Link(href="https://new.example/files/app.exe", text="Windows 下载")],
    )
    deps = Deps(
        search=FakeSearch({}),
        crawler=FakeCrawler({home.url: home, download.url: download}),
        llm=FakeLlm(
            [
                {"download_page_url": "https://new.example/download"},
                {
                    "version": "2.0.0",
                    "download_url": "https://new.example/files/app.exe",
                    "arch": "x64",
                    "file_kind": "exe",
                    "size_bytes": 1000,
                    "confidence": 0.9,
                    "evidence_quote": "最新版本 2.0.0",
                },
            ]
        ),
        storage=LocalStorage(tmp_path, keep=5),
        signing_key=derive_test_key(),
        key_id="test-2026-11",
        threshold=0.60,
        evidence_dir=tmp_path / "evidence",
    )

    seen_hosts = []

    def validate(url, hosts):
        seen_hosts.append(tuple(hosts))
        assert "new.example" in hosts, hosts
        return url

    deps.validate_url = validate
    deps.head_check = lambda url, hosts, **kw: type(
        "H",
        (),
        {
            "content_type": "application/octet-stream",
            "content_length": 1000,
            "final_url": url,
        },
    )()

    job_id = enqueue(session, "extract_release", "new/app")
    handle_job(session, session.get(JobRow, job_id), deps)

    app = session.get(AppRow, "new/app")
    assert app.official_site == "https://new.example/"
    assert app.official_hosts == ["new.example"]
    assert app.status == "landing"
    assert session.query(ReleaseRow).count() == 1
    assert any("new.example" in hosts for hosts in seen_hosts)
