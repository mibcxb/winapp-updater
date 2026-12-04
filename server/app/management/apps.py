from __future__ import annotations

from urllib.parse import urlsplit

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.catalog_build import registrable_domain
from app.jobs import enqueue
from app.models import AppRow, AuditRow, OverrideRow, utcnow

APP_STATUSES = ("active", "landing", "stale", "unresolved")


class AppExistsError(Exception):
    """Raised when creating an app whose key is already taken."""


class AppValidationError(ValueError):
    """Raised when an app field fails validation."""


def _registrable_host(value: str, field: str) -> str:
    try:
        parts = urlsplit(value)
    except ValueError as exc:
        raise AppValidationError(f"{field} is not a valid URL") from exc
    if parts.scheme != "https" or not parts.hostname:
        raise AppValidationError(f"{field} must be an https URL with a host")
    if parts.username or parts.password:
        raise AppValidationError(f"{field} must not contain credentials")
    host = parts.hostname.lower().rstrip(".")
    domain = registrable_domain(host)
    if not domain:
        raise AppValidationError(f"{field} must use a registrable domain")
    return domain


def _validate_key(key: str) -> str:
    key = key.strip()
    if not key or len(key) > 200:
        raise AppValidationError("key is required")
    if any(ch.isspace() for ch in key):
        raise AppValidationError("key must not contain whitespace")
    return key


def create_app_row(
    session: Session,
    *,
    key: str,
    display_name: str,
    official_site: str,
    download_page: str | None = None,
    aliases: list[str] | None = None,
    publisher_names: list[str] | None = None,
    product_names: list[str] | None = None,
    exe_names: list[str] | None = None,
    actor: str = "management",
) -> AppRow:
    key = _validate_key(key)
    if not display_name or not display_name.strip():
        raise AppValidationError("display_name is required")
    if session.get(AppRow, key) is not None:
        raise AppExistsError(key)
    domain = _registrable_host(official_site, "official_site")
    if download_page is not None:
        _registrable_host(download_page, "download_page")

    row = AppRow(
        key=key,
        display_name=display_name.strip(),
        aliases=list(aliases or []),
        publisher_names=list(publisher_names or []),
        product_names=list(product_names or []),
        exe_names=list(exe_names or []),
        official_site=official_site,
        official_hosts=[domain],
        download_page=download_page,
        status="landing",
        tier="normal",
        next_run_at=utcnow(),
    )
    session.add(row)
    session.add(
        AuditRow(
            actor=actor,
            action="app.create",
            key=key,
            detail={"display_name": row.display_name, "official_site": official_site},
        )
    )
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise AppExistsError(key) from exc
    return row


def update_app_fields(
    session: Session,
    key: str,
    *,
    status: str | None = None,
    tier: str | None = None,
    actor: str = "management",
) -> AppRow:
    app = session.get(AppRow, key)
    if app is None:
        raise AppValidationError(f"app not found: {key}")
    if status is not None and status not in APP_STATUSES:
        raise AppValidationError(
            "status must be one of active, landing, stale, unresolved"
        )
    if tier is not None and not tier.strip():
        raise AppValidationError("tier must not be empty")

    detail: dict[str, str] = {}
    if tier is not None:
        app.tier = tier
        detail["tier"] = tier
    if status is not None:
        override = session.get(OverrideRow, key)
        if override is None:
            override = OverrideRow(key=key, patch={}, note="", updated_by=actor)
            session.add(override)
        patch = dict(override.patch or {})
        patch["status"] = status
        override.patch = patch
        override.updated_by = actor
        detail["status"] = status

    session.add(AuditRow(actor=actor, action="app.update", key=key, detail=detail))
    session.commit()
    return app


def batch_refresh(session: Session, keys: list[str]) -> int:
    updated = 0
    for key in keys:
        if session.get(AppRow, key) is None:
            continue
        if enqueue(session, "refresh_app", key) is not None:
            updated += 1
    return updated
