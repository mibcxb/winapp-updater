from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import EvidenceRow

logger = structlog.get_logger("evidence")

_SUFFIXES = {
    "html": ".html",
    "llm": ".json",
    "search": ".json",
    "screenshot": ".png",
}


@dataclass
class EvidenceItem:
    kind: str
    url: str
    content: bytes | None = None
    path: str | None = None


def _suffix(kind: str) -> str:
    return _SUFFIXES.get(kind, ".bin")


def record_evidence(
    session: Session,
    job_id: int,
    key: str,
    evidence_dir: Path,
    items: list[EvidenceItem],
) -> int:
    base = Path(evidence_dir)
    base.mkdir(parents=True, exist_ok=True)
    recorded = 0

    for item in items:
        try:
            if item.content is not None:
                data = item.content
                digest = hashlib.sha256(data).hexdigest()
                target = base / f"{job_id}-{item.kind}-{digest[:16]}{_suffix(item.kind)}"
                if not target.exists():
                    target.write_bytes(data)
                stored_path = str(target)
            elif item.path:
                source = Path(item.path)
                digest = hashlib.sha256(source.read_bytes()).hexdigest()
                stored_path = str(source)
            else:
                continue
        except OSError as exc:
            logger.warning("evidence.store_failed", kind=item.kind, error=str(exc))
            continue

        existing = session.scalar(
            select(EvidenceRow.id).where(
                EvidenceRow.job_id == job_id,
                EvidenceRow.kind == item.kind,
                EvidenceRow.sha256 == digest,
            )
        )
        if existing is not None:
            continue

        session.add(
            EvidenceRow(
                job_id=job_id,
                key=key,
                kind=item.kind,
                url=item.url,
                sha256=digest,
                path=stored_path,
            )
        )
        recorded += 1

    if recorded:
        session.commit()
    return recorded


def purge_evidence(
    session: Session,
    evidence_dir: Path,
    now: datetime,
    retention_days: int = 30,
) -> int:
    cutoff = now - timedelta(days=retention_days)
    rows = session.scalars(select(EvidenceRow).where(EvidenceRow.created_at < cutoff)).all()
    base = Path(evidence_dir).resolve()
    for row in rows:
        path = Path(row.path)
        if not path.is_absolute():
            path = base / path
        try:
            resolved = path.resolve()
        except OSError:
            resolved = None
        # Never unlink outside the evidence directory even if the row path is
        # absolute or contains traversal segments.
        if resolved is not None and resolved.is_relative_to(base):
            try:
                resolved.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning(
                    "evidence.delete_failed", path=str(resolved), error=str(exc)
                )
        session.delete(row)
    session.commit()
    return len(rows)
