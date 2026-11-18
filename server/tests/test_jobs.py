import os
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import init_db
from app.jobs import backoff_seconds, claim, complete, enqueue, fail
from app.models import JobRow


def test_backoff_caps_at_seven_days():
    assert backoff_seconds(0) == 86400
    assert backoff_seconds(1) == 172800
    assert backoff_seconds(2) == 345600
    assert backoff_seconds(10) == 604800


def test_enqueue_is_idempotent_for_active_jobs():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    with Session(engine) as s:
        first = enqueue(s, "extract_release", "google/chrome")
        second = enqueue(s, "extract_release", "google/chrome")
        assert first is not None
        assert second is None
        s.get(JobRow, first).status = "done"
        s.commit()
        assert enqueue(s, "extract_release", "google/chrome") is not None


def test_claim_and_complete_on_sqlite():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    with Session(engine) as s:
        job_id = enqueue(s, "publish", "catalog")
        claimed = claim(s, "worker-1")
        assert claimed is not None
        assert claimed.id == job_id
        assert claimed.status == "running"
        assert claimed.locked_by == "worker-1"
        assert claim(s, "worker-2") is None

        complete(s, job_id)
        s.expire_all()
        done = s.get(JobRow, job_id)
        assert done.status == "done"
        assert done.locked_by is None


def test_fail_requeues_with_backoff():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    with Session(engine) as s:
        job_id = enqueue(s, "extract_release", "vendor/app")
        delay = fail(s, job_id, "boom" * 1000)
        assert delay == 86400

        s.expire_all()
        job = s.get(JobRow, job_id)
        assert job.status == "queued"
        assert job.attempts == 1
        assert job.error is not None and len(job.error) == 2000
        assert job.locked_by is None
        run_after = job.run_after
        if run_after.tzinfo is None:
            run_after = run_after.replace(tzinfo=UTC)
        assert run_after > datetime.now(UTC) + timedelta(hours=23)
        assert claim(s, "worker-1") is None


@pytest.mark.integration
def test_claim_is_exclusive_on_postgres():
    url = os.environ.get("DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("set DATABASE_URL to a postgres database")
    engine = create_engine(url)
    init_db(engine)
    with Session(engine) as s:
        s.query(JobRow).delete()
        s.commit()
        enqueue(s, "publish", "catalog", run_after=datetime.now(UTC) - timedelta(seconds=1))
    with Session(engine) as a, Session(engine) as b:
        job_a = claim(a, "w1")
        job_b = claim(b, "w2")
        assert job_a is not None
        assert job_b is None or job_b.id != job_a.id
