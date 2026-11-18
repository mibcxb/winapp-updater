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
from app.models import AppRow, JobRow, ReleaseRow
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
    )
    deps.head_check = lambda url, hosts: type(
        "H",
        (),
        {
            "content_type": "application/octet-stream",
            "content_length": 1000,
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
