from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import JobRow, utcnow

ACTIVE = ("queued", "running")
MAX_ATTEMPTS = 5
STALE_RUNNING_AFTER = timedelta(hours=2)


RETRY_DELAYS = (300, 1800, 7200, 21600, 86400)
NON_RETRYABLE_MARKERS = ("Download is starting",)


def backoff_seconds(fail_streak: int) -> int:
    index = min(max(fail_streak, 0), len(RETRY_DELAYS) - 1)
    return RETRY_DELAYS[index]


def enqueue(
    session: Session, job_type: str, key: str, run_after: datetime | None = None
) -> int | None:
    existing = session.scalar(
        select(JobRow.id).where(
            JobRow.type == job_type, JobRow.key == key, JobRow.status.in_(ACTIVE)
        )
    )
    if existing is not None:
        return None
    job = JobRow(type=job_type, key=key, run_after=run_after or utcnow())
    session.add(job)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        return None
    return job.id


def claim(session: Session, worker_id: str) -> JobRow | None:
    if session.bind.dialect.name == "postgresql":
        row = session.execute(
            text(
                """
                UPDATE jobs SET status='running', locked_by=:worker, locked_at=now()
                WHERE id = (
                    SELECT id FROM jobs
                    WHERE status='queued' AND run_after <= now()
                    ORDER BY run_after
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                )
                RETURNING id
                """
            ),
            {"worker": worker_id},
        ).first()
        session.commit()
        return session.get(JobRow, row.id) if row else None

    row = session.execute(
        text(
            """
            UPDATE jobs SET status='running', locked_by=:worker, locked_at=:now
            WHERE id = (
                SELECT id FROM jobs
                WHERE status='queued' AND run_after <= :now
                ORDER BY run_after
                LIMIT 1
            )
            AND status='queued'
            RETURNING id
            """
        ),
        {"worker": worker_id, "now": datetime.now(UTC)},
    ).first()
    session.commit()
    return session.get(JobRow, row.id) if row else None


def complete(session: Session, job_id: int) -> None:
    session.execute(
        update(JobRow)
        .where(JobRow.id == job_id)
        .values(status="done", error=None, locked_by=None, locked_at=None)
    )
    session.commit()


def recover_stale_jobs(
    session: Session,
    now: datetime | None = None,
    older_than: timedelta = STALE_RUNNING_AFTER,
) -> int:
    """Requeue or fail running jobs whose worker lock is too old."""
    current = now or utcnow()
    cutoff = current - older_than
    recovered = 0
    rows = session.scalars(select(JobRow).where(JobRow.status == "running")).all()
    for job in rows:
        locked = job.locked_at or job.created_at
        if locked is None:
            continue
        if locked.tzinfo is None:
            locked = locked.replace(tzinfo=UTC)
        if locked > cutoff:
            continue
        job.attempts += 1
        job.error = "worker lock expired"
        job.locked_by = None
        job.locked_at = None
        job.run_after = current - timedelta(seconds=1)
        job.status = "failed" if job.attempts >= MAX_ATTEMPTS else "queued"
        recovered += 1
    if recovered:
        session.commit()
    return recovered


def fail(session: Session, job_id: int, error: str) -> int:
    job = session.get(JobRow, job_id)
    if job is None:
        return 0
    job.attempts += 1
    job.error = error[:2000]
    job.locked_by = None
    job.locked_at = None
    if any(marker in error for marker in NON_RETRYABLE_MARKERS):
        job.attempts = max(job.attempts, MAX_ATTEMPTS)
    job.run_after = datetime.now(UTC) + timedelta(seconds=backoff_seconds(job.attempts - 1))
    job.status = "failed" if job.attempts >= MAX_ATTEMPTS else "queued"
    session.commit()
    return backoff_seconds(job.attempts - 1)
