from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.catalog_build import is_registrable_host, registrable_domain
from app.jobs import enqueue
from app.models import AppRow, AuditRow, OverrideRow, utcnow

APP_STATUSES = ("active", "landing", "stale", "unresolved")
_KEY_SEGMENT_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


class AppExistsError(Exception):
    """Raised when creating an app whose key is already taken."""


class AppValidationError(ValueError):
    """Raised when an app field fails validation."""


def _registrable_host(value: str, field: str) -> str:
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise AppValidationError(f"{field} is not a valid URL") from exc
    if parts.scheme != "https" or not parts.hostname:
        raise AppValidationError(f"{field} must be an https URL with a host")
    if parts.username or parts.password:
        raise AppValidationError(f"{field} must not contain credentials")
    if port not in (None, 443):
        raise AppValidationError(f"{field} port must be 443")
    host = parts.hostname.lower().rstrip(".")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise AppValidationError(f"{field} must not use an IP literal")
    if "." not in host:
        raise AppValidationError(f"{field} must use a registrable domain")
    if not is_registrable_host(host):
        raise AppValidationError(f"{field} must use a registrable domain")
    domain = registrable_domain(host)
    if not domain:
        raise AppValidationError(f"{field} must use a registrable domain")
    return domain


def _validate_key(key: str) -> str:
    if not isinstance(key, str) or not key:
        raise AppValidationError("key is required")
    if len(key) > 200:
        raise AppValidationError("key must be at most 200 characters")
    if key != key.strip():
        raise AppValidationError("key must not have leading or trailing whitespace")
    if ".." in key or "\\" in key:
        raise AppValidationError("key must not contain '..' or '\\'")
    if key.startswith("/") or key.endswith("/"):
        raise AppValidationError("key must not start or end with '/'")
    segments = key.split("/")
    if any(not segment for segment in segments):
        raise AppValidationError("key must not contain empty segments")
    if any(_KEY_SEGMENT_RE.match(segment) is None for segment in segments):
        raise AppValidationError(
            "key segments must match ^[a-z0-9][a-z0-9._-]*$ separated by '/'"
        )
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
    display_name = display_name.strip()
    if len(display_name) > 300:
        raise AppValidationError("display_name must be at most 300 characters")
    if len(official_site) > 500:
        raise AppValidationError("official_site must be at most 500 characters")
    if download_page is not None and len(download_page) > 500:
        raise AppValidationError("download_page must be at most 500 characters")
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
