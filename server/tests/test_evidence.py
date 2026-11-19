import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import init_db
from app.evidence import EvidenceItem, purge_evidence, record_evidence
from app.models import EvidenceRow, JobRow


def make_session():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    return Session(engine)


def test_records_content_and_existing_file_evidence(tmp_path):
    session = make_session()
    job = JobRow(type="refresh_app", key="demo/app", status="running")
    session.add(job)
    session.commit()

    screenshot = tmp_path / "shot.png"
    screenshot.write_bytes(b"png-bytes")

    count = record_evidence(
        session,
        job.id,
        "demo/app",
        tmp_path / "evidence",
        [
            EvidenceItem(kind="html", url="https://demo.com/", content=b"<html>demo</html>"),
            EvidenceItem(kind="screenshot", url="https://demo.com/", path=str(screenshot)),
        ],
    )

    assert count == 2
    rows = session.query(EvidenceRow).order_by(EvidenceRow.id).all()
    assert [row.kind for row in rows] == ["html", "screenshot"]
    assert rows[0].sha256 == hashlib.sha256(b"<html>demo</html>").hexdigest()
    assert Path(rows[0].path).exists()
    assert Path(rows[0].path).read_bytes() == b"<html>demo</html>"
    assert rows[1].path == str(screenshot)


def test_duplicate_evidence_is_not_recorded_twice(tmp_path):
    session = make_session()
    job = JobRow(type="refresh_app", key="demo/app", status="running")
    session.add(job)
    session.commit()
    item = [EvidenceItem(kind="html", url="https://demo.com/", content=b"same")]

    assert record_evidence(session, job.id, "demo/app", tmp_path, item) == 1
    assert record_evidence(session, job.id, "demo/app", tmp_path, item) == 0
    assert session.query(EvidenceRow).count() == 1


def test_purges_old_rows_and_files(tmp_path):
    session = make_session()
    job = JobRow(type="refresh_app", key="demo/app", status="done")
    session.add(job)
    session.commit()

    old_file = tmp_path / "old.html"
    new_file = tmp_path / "new.html"
    old_file.write_text("old", encoding="utf-8")
    new_file.write_text("new", encoding="utf-8")
    now = datetime(2026, 11, 18, tzinfo=UTC)
    session.add(
        EvidenceRow(
            job_id=job.id,
            key="demo/app",
            kind="html",
            url="https://demo.com/",
            sha256="0" * 64,
            path=str(old_file),
            created_at=now - timedelta(days=31),
        )
    )
    session.add(
        EvidenceRow(
            job_id=job.id,
            key="demo/app",
            kind="html",
            url="https://demo.com/",
            sha256="1" * 64,
            path=str(new_file),
            created_at=now - timedelta(days=1),
        )
    )
    session.commit()

    assert purge_evidence(session, tmp_path, now, 30) == 1
    assert not old_file.exists()
    assert new_file.exists()
    assert session.query(EvidenceRow).count() == 1
