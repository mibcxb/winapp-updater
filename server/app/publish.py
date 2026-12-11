from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

import structlog
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.catalog_build import build_catalog_files, entry_is_valid
from app.models import AppRow, OverrideRow, PublishRunRow, ReleaseRow
from app.releases import entry_from_rows
from app.sign import canonical_bytes
from app.site_pages import write_apps_page

logger = structlog.get_logger("publish")


def _content_projection(entries: list[dict]) -> list[dict]:
    """Drop audit-only fields that change on every observation so a no-op
    re-observation does not force a new catalog version."""
    projected = []
    for entry in entries:
        copy = dict(entry)
        latest = dict(copy.get("latest") or {})
        for field in ("confidence", "verified_at", "consecutive_hits"):
            latest.pop(field, None)
        copy["latest"] = latest
        copy.pop("updated_at", None)
        projected.append(copy)
    return projected


def _remove_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
    elif path.exists():
        shutil.rmtree(path, ignore_errors=True)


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
        if os.name != "nt":
            # A relative symlink works both in the API container and in the
            # nginx container, which mount the same directory at different paths.
            temp_link = self.root / ".current.tmp"
            _remove_path(temp_link)
            try:
                os.symlink(Path("releases") / version, temp_link, target_is_directory=True)
            except OSError:
                pass
            else:
                backup = self.root / ".current.old"
                _remove_path(backup)
                if current.exists() or current.is_symlink():
                    os.replace(current, backup)
                os.replace(temp_link, current)
                _remove_path(backup)
                return

        temp = self.root / ".current.tmp"
        _remove_path(temp)
        shutil.copytree(source, temp)
        _remove_path(current)
        os.replace(temp, current)

    def list_releases(self) -> list[str]:
        base = self.root / "releases"
        if not base.exists():
            return []
        return sorted(p.name for p in base.iterdir() if p.is_dir())

    def prune(self, keep: int | None = None) -> int:
        """Delete the oldest releases beyond ``keep`` and return how many went.

        ``current`` lives outside ``releases/`` so it is never a candidate.
        """
        keep = self.keep if keep is None else keep
        releases = self.list_releases()
        removed = 0
        for old in releases[: max(0, len(releases) - keep)]:
            _remove_path(self.root / "releases" / old)
            removed += 1
        return removed

    def _prune(self) -> None:
        self.prune(self.keep)


def _refresh_apps_page(storage: LocalStorage, entries: list[dict], generated_at: datetime) -> None:
    try:
        write_apps_page(Path(storage.root), entries, generated_at)
    except OSError:
        logger.warning("site.apps_page_failed", exc_info=True)


def publish_catalog(
    session: Session,
    signing_key,
    key_id: str,
    storage: LocalStorage,
    now: datetime | None = None,
    force: bool = False,
) -> str:
    now = now or datetime.now(UTC)
    version = now.strftime("%Y%m%dT%H%M%SZ")
    entries = []
    overridden = select(OverrideRow.key)
    for app in session.scalars(
        select(AppRow).where(
            or_(AppRow.status.in_(("active", "landing", "stale")), AppRow.key.in_(overridden))
        )
    ):
        override = session.get(OverrideRow, app.key)
        patch = (override.patch or {}) if override else {}
        effective_status = patch.get("status", app.status)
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
            if has_any_release or effective_status not in ("active", "landing"):
                continue
        entry = entry_from_rows(app, release, override)
        if not entry_is_valid(entry):
            logger.warning("catalog.entry_invalid", app_key=app.key)
            continue
        entries.append(entry)

    content_hash = hashlib.sha256(
        canonical_bytes({"key_id": key_id, "entries": _content_projection(entries)})
    ).hexdigest()
    current_index = Path(storage.root) / "current" / "index.json"
    last_run = session.scalar(select(PublishRunRow).order_by(PublishRunRow.id.desc()).limit(1))
    if (
        not force
        and last_run is not None
        and (last_run.stats or {}).get("content_sha256") == content_hash
        and current_index.exists()
    ):
        logger.info("catalog.unchanged", catalog_version=last_run.catalog_version)
        _refresh_apps_page(storage, entries, now)
        return last_run.catalog_version

    files = build_catalog_files(entries, signing_key, key_id, now)
    storage.publish(files, version)
    _refresh_apps_page(storage, entries, now)
    session.add(
        PublishRunRow(
            catalog_version=version,
            stats={
                "apps": len(entries),
                "updatable": sum(1 for e in entries if e["download"]["type"] == "direct"),
                "content_sha256": content_hash,
            },
            key_id=key_id,
        )
    )
    session.commit()
    return version
