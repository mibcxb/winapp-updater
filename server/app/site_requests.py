from __future__ import annotations

import hashlib
import secrets
from urllib.parse import urlsplit

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import _site_slug, _validated_submission_url
from app.catalog_build import registrable_domain
from app.jobs import enqueue
from app.models import AppRow, AuditRow, SiteRequestRow, utcnow


def _unique_app_key(
    session: Session,
    row: SiteRequestRow,
    source_url: str,
    root: str,
) -> tuple[str, AppRow | None]:
    publisher = _site_slug(row.publisher or "user")
    product = _site_slug(row.product_name or row.display_name)
    base = f"{publisher}/{product}"[:200]
    if base.endswith("/app") and root:
        label = _site_slug(root.split(".")[0])
        if label and label != "app":
            base = f"{publisher}/{label}"[:200]
    app = session.get(AppRow, base)
    if app is None:
        return base, None
    if app.official_site == source_url and app.display_name == row.display_name:
        return base, app
    digest = hashlib.sha256(
        f"{row.display_name}|{source_url}".encode()
    ).hexdigest()[:8]
    candidate = f"{base}-{digest}"[:200]
    app = session.get(AppRow, candidate)
    if app is None:
        return candidate, None
    if app.official_site == source_url and app.display_name == row.display_name:
        return candidate, app
    fallback = f"{base}-{digest}-{secrets.token_hex(2)}"[:200]
    return fallback, session.get(AppRow, fallback)


GITHUB_HOST = "github.com"
GITHUB_REDIRECT_HOSTS = (
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
)


def github_repo_name(url: str | None) -> str | None:
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower().removeprefix("www.")
    if host != GITHUB_HOST:
        return None
    segments = [segment for segment in parts.path.split("/") if segment]
    if len(segments) < 2:
        return None
    repo = segments[1].removesuffix(".git")
    return repo or None


def github_hosts_for(root: str) -> list[str]:
    if root == GITHUB_HOST:
        return [GITHUB_HOST, *GITHUB_REDIRECT_HOSTS]
    return [root]


def _github_asset(url: object, kind: object) -> bool:
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    path = parts.path.lower()
    is_asset = (
        (host.removeprefix("www.") == GITHUB_HOST and "/releases/download/" in path)
        or host.endswith("githubusercontent.com")
    )
    if not is_asset:
        return False
    return (
        str(kind or "").lower() in {"exe", "msi"}
        or path.endswith(".exe")
        or path.endswith(".msi")
    )


def should_auto_approve(row: SiteRequestRow, result: dict) -> bool:
    """Only auto-approve GitHub-hosted apps with a release installer asset."""
    source_url = result.get("source_url") or row.url
    repo = github_repo_name(source_url)
    if repo is None:
        return False
    if not _github_asset(result.get("download_url"), result.get("kind")):
        return False
    repo_key = _name_key(repo)
    if len(repo_key) < 3:
        return False
    for value in (row.display_name, row.product_name):
        name_key = _name_key(value)
        if len(name_key) >= 3 and (
            repo_key in name_key or name_key in repo_key
        ):
            return True
    return False


def _app_host(app: AppRow) -> str:
    if not isinstance(app.official_site, str):
        return ""
    try:
        host = urlsplit(app.official_site).hostname or ""
    except ValueError:
        return ""
    return host.lower().removeprefix("www.")


def _name_key(value: str | None) -> str:
    return "".join(char for char in (value or "").lower() if char.isalnum())


def _names_match(app: AppRow, row: SiteRequestRow) -> bool:
    existing = _name_key(app.display_name)
    if not existing:
        return False
    for value in (row.display_name, row.product_name):
        candidate = _name_key(value)
        if candidate and (existing in candidate or candidate in existing):
            return True
    return False


def _find_app_by_host(
    session: Session, host: str, source_url: str, row: SiteRequestRow
) -> AppRow | None:
    """Reuse an existing app when the submission clearly targets it.

    A user submitting "7-Zip 24.09 (x64)" for https://www.7-zip.org/ should
    update the existing 7zip/7zip entry instead of creating a duplicate, but
    different products on one vendor domain (WeChat vs QQ, Chrome vs Drive)
    must stay separate.
    """
    matches: list[AppRow] = []
    for app in session.scalars(select(AppRow)):
        if app.official_site == source_url:
            matches.append(app)
            continue
        if _app_host(app) == host and _names_match(app, row):
            matches.append(app)
    if not matches:
        return None
    matches.sort(key=lambda app: (len(app.key), app.key))
    return matches[0]


def approve_request(
    session: Session, request_id: str, note: str, actor: str = "api"
) -> dict:
    """Approve a parsed site request and enqueue the first refresh job.

    Shared by the public admin API and the management console so both paths
    validate the submitted URL and create/refresh the app the same way.
    """
    row = session.get(SiteRequestRow, request_id)
    if row is None:
        raise HTTPException(404, "not found")
    if row.status != "parsed":
        raise HTTPException(409, "site request is not parsed")
    result = row.result or {}
    source_url = result.get("source_url") or row.url
    host = _validated_submission_url(source_url).lower().removeprefix("www.")
    root = registrable_domain(host)

    app = _find_app_by_host(session, host, source_url, row)
    if app is not None:
        key = app.key
    else:
        key, app = _unique_app_key(session, row, source_url, root)

    if app is None:
        app = AppRow(
            key=key,
            display_name=row.display_name,
            aliases=[],
            publisher_names=[row.publisher or row.display_name],
            product_names=[row.product_name or row.display_name],
            exe_names=[row.exe_name] if row.exe_name else [],
            official_site=source_url,
            official_hosts=github_hosts_for(root),
            download_page=source_url,
            status="landing",
            tier="normal",
            next_run_at=utcnow(),
            fail_streak=0,
        )
        session.add(app)
    else:
        if not app.official_site:
            app.official_site = source_url
        app.official_hosts = sorted(
            {*(app.official_hosts or []), *github_hosts_for(root)}
        )
        if not app.download_page:
            app.download_page = source_url
        app.status = "landing"
        app.next_run_at = utcnow()
        app.fail_streak = 0
        if not app.publisher_names:
            app.publisher_names = [row.publisher or row.display_name]
        if not app.product_names:
            app.product_names = [row.product_name or row.display_name]
        if not app.exe_names and row.exe_name:
            app.exe_names = [row.exe_name]

    row.status = "approved"
    row.note = note
    session.add(
        AuditRow(
            actor=actor,
            action="site_request.approve",
            key=key,
            detail={"request_id": request_id, "source_url": source_url},
        )
    )
    session.commit()
    enqueue(session, "refresh_app", key)
    return {"ok": True, "request_id": request_id, "key": key}


def reject_request(
    session: Session, request_id: str, note: str, actor: str = "api"
) -> dict:
    """Reject a site request that has not been finalized yet."""
    row = session.get(SiteRequestRow, request_id)
    if row is None:
        raise HTTPException(404, "not found")
    if row.status in ("approved", "rejected"):
        raise HTTPException(409, "site request is already finalized")
    row.status = "rejected"
    row.note = note
    session.add(
        AuditRow(
            actor=actor,
            action="site_request.reject",
            key=row.id,
            detail={"request_id": request_id, "note": note},
        )
    )
    session.commit()
    return {"ok": True}
