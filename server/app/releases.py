from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.extract import Candidate
from app.models import AppRow, OverrideRow, ReleaseRow, utcnow


def upsert_release(
    session: Session,
    key: str,
    candidate: Candidate,
    download_type: str | None = None,
    size: int | None = None,
    sha256: str | None = None,
) -> ReleaseRow:
    latest = session.scalar(
        select(ReleaseRow).where(ReleaseRow.key == key).order_by(ReleaseRow.id.desc()).limit(1)
    )
    if latest and latest.version == candidate.version and candidate.version is not None:
        latest.consecutive_hits += 1
        latest.verified_at = utcnow()
        latest.source_url = candidate.source_url
        latest.download = _download_dict(candidate, download_type, size=size, sha256=sha256)
        session.commit()
        return latest
    row = ReleaseRow(
        key=key,
        version=candidate.version,
        release_date=candidate.release_date,
        download=_download_dict(candidate, download_type, size=size, sha256=sha256),
        source_url=candidate.source_url,
        confidence=candidate.confidence,
        consecutive_hits=1,
        verified_at=utcnow(),
    )
    session.add(row)
    session.commit()
    return row


def _download_dict(
    candidate: Candidate,
    download_type: str | None = None,
    size: int | None = None,
    sha256: str | None = None,
) -> dict:
    return {
        "type": download_type
        if download_type is not None
        else ("direct" if candidate.download_url else "landing"),
        "url": candidate.download_url,
        "arch": candidate.arch,
        "kind": candidate.kind,
        "size": size if size is not None else candidate.size,
        "sha256": sha256 if sha256 is not None else candidate.sha256,
        "signature_required": True,
        "install_args": None,
    }


def _deep_merge(target: dict, patch: dict) -> None:
    for field, value in patch.items():
        current = target.get(field)
        if isinstance(current, dict) and isinstance(value, dict):
            _deep_merge(current, value)
        else:
            target[field] = value


def _iso(value: datetime | None) -> str:
    value = value or utcnow()
    text = value.isoformat()
    if text.endswith("+00:00"):
        return text[:-6] + "Z"
    if "+" not in text and not text.endswith("Z"):
        return text + "Z"
    return text


def entry_from_rows(app: AppRow, release: ReleaseRow | None, override: OverrideRow | None) -> dict:
    site = app.official_site or ""
    entry = {
        "key": app.key,
        "display_name": app.display_name,
        "aliases": app.aliases or [],
        "match": {
            "publisher_names": app.publisher_names or [],
            "product_names": app.product_names or [],
            "exe_names": app.exe_names or [],
        },
        "official_site": site,
        "download_page": app.download_page or site,
        "latest": {
            "version": release.version if release else None,
            "release_date": release.release_date if release else None,
            "confidence": release.confidence if release else 0.0,
            "source_url": release.source_url if release else site,
            "verified_at": _iso(release.verified_at) if release else _iso(app.updated_at),
            "consecutive_hits": release.consecutive_hits if release else 0,
        },
        "download": dict(release.download)
        if release
        else {
            "type": "landing",
            "signature_required": True,
        },
        "allowed_hosts": app.official_hosts or [],
        "fallback_url": app.download_page or site,
        "status": app.status,
        "updated_at": _iso(app.updated_at),
    }
    if override:
        patch = override.patch or {}
        for field, value in patch.items():
            if field == "latest_version":
                continue
            if field in ("download", "latest", "match"):
                if not isinstance(value, dict):
                    continue
                target = entry.setdefault(field, {})
                if isinstance(target, dict):
                    _deep_merge(target, value)
                else:
                    entry[field] = value
            elif field in entry:
                entry[field] = value
        latest = entry.get("latest")
        if "latest_version" in patch and isinstance(latest, dict):
            latest["version"] = patch["latest_version"]
    return entry
