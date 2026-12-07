from __future__ import annotations

import ipaddress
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
    peer = request.client.host if request.client else ""
    if peer:
        try:
            address = ipaddress.ip_address(peer)
        except ValueError:
            address = None
        if address is not None and not (
            address.is_private or address.is_loopback or address.is_link_local
        ):
            return peer
    real = request.headers.get("x-real-ip", "").strip()
    if real:
        return real
    forwarded = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
    if forwarded:
        return forwarded
    return peer or "unknown"


class KeywordReportLimiter:
    """Small in-process limiter; the API runs as a single instance."""

    def __init__(self, max_ips: int = 10000) -> None:
        self.max_ips = max_ips
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, now: float) -> None:
        cutoff = now - 86400
        for ip in [ip for ip, events in self._events.items() if not events or events[-1] < cutoff]:
            self._events.pop(ip, None)
        if len(self._events) > self.max_ips:
            ordered = sorted(
                self._events.items(),
                key=lambda item: item[1][-1] if item[1] else 0,
            )
            for ip, _ in ordered[: len(self._events) - self.max_ips]:
                self._events.pop(ip, None)

    def allow(
        self,
        ip: str,
        *,
        max_per_hour: int,
        max_per_day: int,
        now: float | None = None,
    ) -> bool:
        now = time.monotonic() if now is None else now
        self._prune(now)
        if ip not in self._events and len(self._events) >= self.max_ips:
            return False
        events = self._events[ip]
        while events and now - events[0] >= 86400:
            events.popleft()
        hourly = sum(1 for stamp in events if now - stamp < 3600)
        return hourly < max_per_hour and len(events) < max_per_day

    def record(self, ip: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        self._events[ip].append(now)


def record_keyword(session: Session, query: str) -> None:
    raw = query.strip()
    normalized = normalize_keyword(raw)
    now = utcnow()
    dialect = session.bind.dialect.name if session.bind is not None else "sqlite"
    values = {
        "keyword": raw,
        "normalized": normalized,
        "count": 1,
        "first_seen_at": now,
        "last_seen_at": now,
    }
    update = {"count": KeywordSearchRow.count + 1, "last_seen_at": now}
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        statement = pg_insert(KeywordSearchRow).values(**values)
        statement = statement.on_conflict_do_update(
            index_elements=[KeywordSearchRow.normalized], set_=update
        )
        session.execute(statement)
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert

        statement = sqlite_insert(KeywordSearchRow).values(**values)
        statement = statement.on_conflict_do_update(
            index_elements=[KeywordSearchRow.normalized], set_=update
        )
        session.execute(statement)
    else:
        row = session.scalar(
            select(KeywordSearchRow).where(KeywordSearchRow.normalized == normalized)
        )
        if row is None:
            session.add(KeywordSearchRow(**values))
        else:
            row.count += 1
            row.last_seen_at = now
    session.commit()
