import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import init_db
from app.jobs import (
    MAX_ATTEMPTS,
    backoff_seconds,
    claim,
    complete,
    enqueue,
    fail,
    recover_stale_jobs,
)
from app.models import JobRow


def test_backoff_uses_fast_initial_retries():
    assert backoff_seconds(0) == 300
    assert backoff_seconds(1) == 1800
    assert backoff_seconds(2) == 7200
    assert backoff_seconds(3) == 21600
    assert backoff_seconds(4) == 86400
    assert backoff_seconds(10) == 86400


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
        assert claimed.attempts == 0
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
        assert delay == 300

        s.expire_all()
        job = s.get(JobRow, job_id)
        assert job.status == "queued"
        assert job.attempts == 1
        assert job.error is not None and len(job.error) == 2000
        assert job.locked_by is None
        run_after = job.run_after
        if run_after.tzinfo is None:
            run_after = run_after.replace(tzinfo=UTC)
        assert run_after > datetime.now(UTC) + timedelta(minutes=4)
        assert claim(s, "worker-1") is None


def test_claim_is_exclusive_on_sqlite(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'jobs.sqlite'}")
    init_db(engine)
    with Session(engine) as s:
        assert enqueue(s, "publish", "catalog") is not None

    with Session(engine) as a, Session(engine) as b:
        job_a = claim(a, "w1")
        job_b = claim(b, "w2")
        assert job_a is not None
        assert job_a.status == "running"
        assert job_a.locked_by == "w1"
        assert job_b is None


def test_claim_fail_backoff_tracks_fail_streak():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    with Session(engine) as s:
        job_id = enqueue(s, "extract_release", "vendor/streak")

        assert claim(s, "worker-1") is not None
        assert fail(s, job_id, "boom") == 300
        s.expire_all()
        assert s.get(JobRow, job_id).attempts == 1

        job = s.get(JobRow, job_id)
        job.run_after = datetime.now(UTC) - timedelta(seconds=1)
        s.commit()

        assert claim(s, "worker-2") is not None
        assert fail(s, job_id, "boom again") == 1800
        s.expire_all()
        assert s.get(JobRow, job_id).attempts == 2


def test_fail_marks_job_failed_after_five_attempts():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    with Session(engine) as s:
        job_id = enqueue(s, "extract_release", "vendor/capped")

        delays = []
        for _ in range(4):
            job = s.get(JobRow, job_id)
            job.locked_by = "worker-1"
            job.locked_at = datetime.now(UTC)
            s.commit()
            delays.append(fail(s, job_id, "boom"))
            assert s.get(JobRow, job_id).status == "queued"

        job = s.get(JobRow, job_id)
        job.locked_by = "worker-1"
        job.locked_at = datetime.now(UTC)
        s.commit()
        delays.append(fail(s, job_id, "boom"))

        s.expire_all()
        job = s.get(JobRow, job_id)
        assert delays == [300, 1800, 7200, 21600, 86400]
        assert job.attempts == 5
        assert job.status == "failed"
        assert job.locked_by is None
        assert job.locked_at is None


def test_fail_marks_download_start_errors_as_failed_immediately():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    with Session(engine) as s:
        job_id = enqueue(s, "extract_release", "vendor/download")
        assert claim(s, "worker-1") is not None

        fail(s, job_id, "Page.goto: Download is starting")

        s.expire_all()
        job = s.get(JobRow, job_id)
        assert job.attempts == MAX_ATTEMPTS
        assert job.status == "failed"


def test_recover_stale_running_jobs_requeues_orphaned_lock():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    with Session(engine) as s:
        job_id = enqueue(s, "extract_release", "gimp/gimp")
        assert claim(s, "dead-worker") is not None
        job = s.get(JobRow, job_id)
        job.locked_at = datetime.now(UTC) - timedelta(hours=3)
        s.commit()

        now = datetime.now(UTC)
        assert recover_stale_jobs(s, now=now) == 1
        s.expire_all()
        recovered = s.get(JobRow, job_id)
        assert recovered.status == "queued"
        assert recovered.locked_by is None
        assert recovered.locked_at is None
        assert recovered.attempts == 1
        assert recovered.error == "worker lock expired"
        claimed = claim(s, "new-worker")
        assert claimed is not None
        assert claimed.id == job_id


def test_recover_stale_running_jobs_skips_fresh_lock():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    with Session(engine) as s:
        job_id = enqueue(s, "extract_release", "vendor/app")
        assert claim(s, "live-worker") is not None
        job = s.get(JobRow, job_id)
        job.locked_at = datetime.now(UTC) - timedelta(minutes=5)
        s.commit()

        assert recover_stale_jobs(s, now=datetime.now(UTC)) == 0
        s.expire_all()
        still_running = s.get(JobRow, job_id)
        assert still_running.status == "running"
        assert still_running.locked_by == "live-worker"


def test_enqueue_rejects_duplicate_active_job(monkeypatch):
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    with Session(engine) as s:
        s.add(JobRow(type="publish", key="catalog", status="queued"))
        s.commit()

        # Simulate a race: the pre-check misses the row already inserted directly.
        monkeypatch.setattr(Session, "scalar", lambda *_args, **_kwargs: None)
        assert enqueue(s, "publish", "catalog") is None

    with Session(engine) as s:
        assert s.query(JobRow).count() == 1


@pytest.mark.integration
def test_claim_is_exclusive_on_postgres():
    url = os.environ.get("DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("set DATABASE_URL to a postgres database")
    engine = create_engine(url)
    init_db(engine)
    key = f"catalog-{uuid.uuid4().hex}"
    run_after = datetime.now(UTC) - timedelta(seconds=1)
    with Session(engine) as s:
        enqueue(s, "publish", key, run_after=run_after)

    # claim() commits immediately, so exclusivity comes from status='running',
    # not from a row lock held by the first session.
    with Session(engine) as a, Session(engine) as b:
        job_a = claim(a, "w1")
        job_b = claim(b, "w2")
        assert job_a is not None
        assert job_a.key == key
        assert job_a.status == "running"
        assert job_a.locked_by == "w1"
        assert job_b is None

    with Session(engine) as s:
        s.query(JobRow).filter(JobRow.key == key).delete()
        s.commit()
