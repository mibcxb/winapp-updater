from __future__ import annotations

import hashlib
import secrets

from fastapi import HTTPException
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
    host = _validated_submission_url(source_url)
    root = registrable_domain(host)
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
            official_hosts=[root],
            download_page=source_url,
            status="landing",
            tier="normal",
            next_run_at=utcnow(),
            fail_streak=0,
        )
        session.add(app)
    else:
        app.official_site = source_url
        app.official_hosts = sorted({*(app.official_hosts or []), root})
        app.download_page = source_url
        app.status = "landing"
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
