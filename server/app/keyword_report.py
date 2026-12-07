from __future__ import annotations

import re
import time
from collections import defaultdict, deque

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import KeywordSearchRow, utcnow

_SPACE = re.compile(r"\s+")


def normalize_keyword(value: str) -> str:
    return _SPACE.sub(" ", value.strip().lower())


def client_ip(request: Request) -> str:
    real = request.headers.get("x-real-ip", "").strip()
    if real:
        return real
    forwarded = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


class KeywordReportLimiter:
    """Small in-process limiter; the API runs as a single instance."""

    def __init__(self) -> None:
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def allow(
        self,
        ip: str,
        *,
        max_per_hour: int,
        max_per_day: int,
        now: float | None = None,
    ) -> bool:
        now = time.monotonic() if now is None else now
        events = self._events[ip]
        while events and now - events[0] >= 86400:
            events.popleft()
        hourly = sum(1 for stamp in events if now - stamp < 3600)
        return hourly < max_per_hour and len(events) < max_per_day

    def record(self, ip: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        self._events[ip].append(now)


def record_keyword(session: Session, query: str) -> KeywordSearchRow:
    raw = query.strip()
    normalized = normalize_keyword(raw)
    now = utcnow()
    row = session.scalar(
        select(KeywordSearchRow).where(KeywordSearchRow.normalized == normalized)
    )
    if row is None:
        row = KeywordSearchRow(
            keyword=raw,
            normalized=normalized,
            count=1,
            first_seen_at=now,
            last_seen_at=now,
        )
        session.add(row)
    else:
        row.count += 1
        row.last_seen_at = now
    session.commit()
    return row
