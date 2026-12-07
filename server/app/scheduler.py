from __future__ import annotations

import random
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.jobs import backoff_seconds, enqueue
from app.keyword_research import schedule_keyword_research
from app.log import configure_logging
from app.models import AppRow

TTL = {"hot": 12 * 3600, "normal": 24 * 3600, "stale": 7 * 24 * 3600}


def compute_next_run(
    now: datetime, status: str, tier: str, fail_streak: int, rng: random.Random | None = None
) -> datetime:
    rng = rng or random.Random()
    if fail_streak > 0:
        return now + timedelta(seconds=backoff_seconds(fail_streak - 1))
    key = "stale" if status == "stale" else tier
    base = TTL.get(key, TTL["normal"])
    return now + timedelta(seconds=base * rng.uniform(0.9, 1.1))


def enqueue_expire(session: Session, now: datetime | None = None) -> int | None:
    return enqueue(session, "expire_stale", "__maintenance__", run_after=now)


def schedule_due(session: Session, now: datetime | None = None, limit: int = 100) -> int:
    now = now or datetime.now(UTC)
    count = 0
    due = session.scalars(select(AppRow).where(AppRow.next_run_at <= now).limit(limit)).all()
    for app in due:
        job_type = "discover_site" if not app.official_site else "extract_release"
        job_id = enqueue(session, job_type, app.key)
        app.next_run_at = compute_next_run(now, app.status, app.tier, app.fail_streak)
        if job_id is not None:
            count += 1
    session.commit()
    return count


def main() -> None:
    from app.config import Settings
    from app.db import make_engine, session_factory

    configure_logging()
    settings = Settings.from_env()
    factory = session_factory(make_engine(settings.database_url))
    last_expire = 0.0
    while True:
        with factory() as session:
            schedule_due(session)
            schedule_keyword_research(session)
            if time.monotonic() - last_expire >= 3600:
                enqueue_expire(session)
                last_expire = time.monotonic()
        time.sleep(60)


if __name__ == "__main__":
    main()
