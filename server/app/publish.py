from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog_build import build_catalog_files, entry_is_valid
from app.models import AppRow, OverrideRow, PublishRunRow, ReleaseRow
from app.releases import entry_from_rows

logger = structlog.get_logger("publish")


class LocalStorage:
    def __init__(self, root: Path, keep: int = 5):
        self.root = Path(root)
        self.keep = keep

    def publish(self, files: dict[str, bytes], version: str) -> str:
        target = self.root / "releases" / version
        target.mkdir(parents=True, exist_ok=True)
        for name, data in sorted(files.items(), key=lambda kv: kv[0] == "index.json"):
            (target / name).write_bytes(data)
        self.promote(version)
        self._prune()
        return version

    def promote(self, version: str) -> None:
        source = self.root / "releases" / version
        current = self.root / "current"
        if current.exists():
            shutil.rmtree(current)
        shutil.copytree(source, current)

    def list_releases(self) -> list[str]:
        base = self.root / "releases"
        if not base.exists():
            return []
        return sorted(p.name for p in base.iterdir() if p.is_dir())

    def _prune(self) -> None:
        releases = self.list_releases()
        for old in releases[: max(0, len(releases) - self.keep)]:
            shutil.rmtree(self.root / "releases" / old)


def publish_catalog(
    session: Session, signing_key, key_id: str, storage: LocalStorage, now: datetime | None = None
) -> str:
    now = now or datetime.now(UTC)
    version = now.strftime("%Y%m%dT%H%M%SZ")
    entries = []
    for app in session.scalars(
        select(AppRow).where(AppRow.status.in_(("active", "landing", "stale")))
    ):
        release = session.scalar(
            select(ReleaseRow)
            .where(ReleaseRow.key == app.key, ReleaseRow.published.is_(True))
            .order_by(ReleaseRow.id.desc())
            .limit(1)
        )
        if release is None:
            has_any_release = (
                session.scalar(select(ReleaseRow.id).where(ReleaseRow.key == app.key).limit(1))
                is not None
            )
            if has_any_release or app.status not in ("active", "landing"):
                continue
        override = session.get(OverrideRow, app.key)
        entry = entry_from_rows(app, release, override)
        if not entry_is_valid(entry):
            logger.warning("catalog.entry_invalid", app_key=app.key)
            continue
        entries.append(entry)
    files = build_catalog_files(entries, signing_key, key_id, now)
    storage.publish(files, version)
    session.add(
        PublishRunRow(
            catalog_version=version,
            stats={
                "apps": len(entries),
                "updatable": sum(1 for e in entries if e["download"]["type"] == "direct"),
            },
            key_id=key_id,
        )
    )
    session.commit()
    return version
