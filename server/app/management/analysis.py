from __future__ import annotations

import base64
import binascii
import secrets
from urllib.parse import urlsplit

from nacl.signing import SigningKey
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog_build import registrable_domain
from app.config import Settings
from app.extract import Candidate
from app.gates import evaluate
from app.jobs import enqueue
from app.models import AnalysisRow, AppRow, AuditRow, OverrideRow, ReleaseRow, utcnow
from app.publish import LocalStorage, publish_catalog
from app.releases import upsert_release
from app.urlguard import UrlRejected, hash_download, head_check, validate_url

PUBLISHED_MODES = frozenset({"publish", "manual_verify", "force"})
VALID_MODES = PUBLISHED_MODES | {"save"}


class AnalysisConflict(Exception):
    """Raised when an analysis request cannot be created or adopted."""


def create_analysis(
    session: Session,
    *,
    target_type: str,
    app_key: str | None,
    url: str | None,
    created_by: str = "management",
) -> AnalysisRow:
    if target_type not in ("app", "url"):
        raise AnalysisConflict("target_type must be app or url")

    resolved_app_key: str | None = None
    resolved_url: str | None = None
    if target_type == "app":
        if not app_key:
            raise AnalysisConflict("app_key required")
        app = session.get(AppRow, app_key)
        if app is None:
            raise AnalysisConflict(f"app not found: {app_key}")
        resolved_url = app.official_site or app.download_page
        if not resolved_url:
            raise AnalysisConflict("app has no official_site or download_page")
        resolved_app_key = app.key
    else:
        if not url:
            raise AnalysisConflict("url required")
        try:
            host = urlsplit(url).hostname
        except ValueError as exc:
            raise AnalysisConflict(f"invalid url: {url!r}") from exc
        if not host:
            raise AnalysisConflict(f"invalid url: {url!r}")
        try:
            validate_url(url, [host])
        except UrlRejected as exc:
            raise AnalysisConflict(f"invalid url: {exc}") from exc
        resolved_url = url

    row = AnalysisRow(
        id=secrets.token_hex(16),
        target_type=target_type,
        app_key=resolved_app_key,
        url=resolved_url,
        status="queued",
        result={},
        created_by=created_by,
    )
    session.add(row)
    row.job_id = enqueue(session, "analyze_site", f"analysis/{row.id}")
    session.add(
        AuditRow(
            actor="management",
            action="analysis.create",
            key=row.id,
            detail={"target_type": target_type, "app_key": resolved_app_key},
        )
    )
    session.commit()
    return row


def get_analysis(session: Session, analysis_id: str) -> AnalysisRow | None:
    return session.get(AnalysisRow, analysis_id)


def list_analyses(
    session: Session, status: str | None = None, limit: int = 100
) -> list[AnalysisRow]:
    limit = max(1, min(limit, 200))
    stmt = select(AnalysisRow)
    if status is not None:
        stmt = stmt.where(AnalysisRow.status == status)
    stmt = stmt.order_by(
        AnalysisRow.created_at.desc(), AnalysisRow.id.desc()
    ).limit(limit)
    return list(session.scalars(stmt))


def _candidate_from_result(result: dict) -> Candidate:
    confidence = result.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        confidence = 0.0
    return Candidate(
        version=result.get("version"),
        release_date=result.get("release_date"),
        download_url=result.get("download_url"),
        arch=result.get("arch"),
        kind=result.get("kind"),
        size=result.get("size"),
        confidence=float(confidence),
        source_url=result.get("source_url") or "",
        evidence_quote=result.get("evidence_quote") or "",
        sha256=result.get("sha256"),
    )


def _host(url: str | None) -> str | None:
    if not url:
        return None
    try:
        return urlsplit(url).hostname
    except ValueError:
        return None


def _domain(url: str | None) -> str | None:
    host = _host(url)
    return registrable_domain(host) if host else None


def _previous_version(session: Session, app_key: str) -> str | None:
    return session.scalar(
        select(ReleaseRow.version)
        .where(ReleaseRow.key == app_key, ReleaseRow.published.is_(True))
        .order_by(ReleaseRow.id.desc())
        .limit(1)
    )


def adopt_analysis(
    session: Session,
    analysis_id: str,
    *,
    mode: str,
    note: str,
    allow_host: bool,
    settings: Settings,
    app_key: str | None = None,
) -> dict:
    analysis = session.get(AnalysisRow, analysis_id)
    if analysis is None:
        raise AnalysisConflict("analysis not found")
    if analysis.status != "parsed":
        raise AnalysisConflict("analysis is not parsed")
    if mode not in VALID_MODES:
        raise AnalysisConflict(f"unknown mode: {mode}")

    target_key = app_key or analysis.app_key
    if not target_key:
        raise AnalysisConflict("app_key required")
    app = session.get(AppRow, target_key)
    if app is None:
        raise AnalysisConflict(f"app not found: {target_key}")

    if mode in ("manual_verify", "force") and not (note or "").strip():
        raise AnalysisConflict(f"{mode} requires a note")

    candidate = _candidate_from_result(analysis.result or {})

    override = session.get(OverrideRow, app.key)
    override_before = dict(override.patch or {}) if override is not None else None

    # Work on copies first so a rejected host leaves the app untouched. The
    # source page domain belongs to the app; an explicitly allowed download
    # domain only belongs to the override's allowed_hosts.
    official_hosts = list(app.official_hosts or [])
    source_domain = _domain(candidate.source_url)
    if source_domain and source_domain not in official_hosts:
        official_hosts.append(source_domain)

    override_hosts = set((override.patch or {}).get("allowed_hosts") or []) if override else set()
    allowed_host: str | None = None
    download_domain = _domain(candidate.download_url)
    if download_domain and download_domain not in set(official_hosts) | override_hosts:
        if not allow_host:
            raise AnalysisConflict("download host not allowed")
        allowed_host = download_domain
        override_hosts.add(download_domain)

    evaluate_hosts = sorted(set(official_hosts) | override_hosts)

    previous_version = _previous_version(session, app.key)
    required_hits = settings.consecutive_hits_required
    hits = required_hits if mode == "manual_verify" else 1

    outcome = evaluate(
        candidate,
        previous_version,
        evaluate_hosts,
        required_hits,
        hits,
        validate=validate_url,
        head=head_check,
        digest=hash_download if settings.compute_download_hash else None,
        max_hash_bytes=settings.download_hash_max_bytes,
        trust_hash=settings.trust_download_hash and settings.compute_download_hash,
    )

    if mode == "publish":
        if not outcome.publish:
            raise AnalysisConflict("gate did not approve publish")
    elif mode == "save":
        if not outcome.persist:
            raise AnalysisConflict("gate did not allow saving")
    elif mode == "manual_verify":
        if not outcome.persist:
            raise AnalysisConflict("gate did not allow persisting")
    else:  # force
        if not (outcome.persist and not outcome.publish):
            raise AnalysisConflict("force requires persist without publish")

    publishing = mode in PUBLISHED_MODES
    signing_key: SigningKey | None = None
    if publishing:
        if not settings.signing_key_b64:
            raise AnalysisConflict("SIGNING_KEY_B64 not configured")
        try:
            signing_key = SigningKey(base64.b64decode(settings.signing_key_b64))
        except (binascii.Error, ValueError, TypeError) as exc:
            raise AnalysisConflict("SIGNING_KEY_B64 invalid") from exc

    catalog_version: str | None = None

    try:
        release = upsert_release(
            session,
            app.key,
            candidate,
            download_type=outcome.download_type,
            size=outcome.size,
            sha256=outcome.sha256,
        )
        # Never unpublish a live release when saving a draft. New rows already
        # default to unpublished.
        if publishing:
            release.published = True

        app.official_hosts = official_hosts
        app.download_page = candidate.source_url
        if mode in PUBLISHED_MODES:
            app.status = outcome.status
        elif app.status not in ("active", "stale"):
            app.status = "landing"
        app.last_run_at = utcnow()

        if override is None and allowed_host is not None:
            override = OverrideRow(
                key=app.key, patch={}, note="", updated_by="management"
            )
            session.add(override)

        override_after: dict | None = None
        if override is not None:
            patch = dict(override.patch or {})
            patch["download_page"] = candidate.source_url
            allowed_hosts = set(patch.get("allowed_hosts") or []) | set(
                app.official_hosts or []
            )
            if allowed_host is not None:
                allowed_hosts.add(allowed_host)
            patch["allowed_hosts"] = sorted(allowed_hosts)
            override.patch = patch
            override.updated_by = "management"
            override_after = dict(patch)

        analysis.status = "adopted" if publishing else "saved"
        analysis.adopted_mode = mode
        # Persist the resolved target so URL analyses remain adoptable (and
        # linked to the app) after a reload.
        analysis.app_key = app.key

        if publishing and signing_key is not None:
            catalog_version = publish_catalog(
                session,
                signing_key,
                settings.signing_key_id,
                LocalStorage(settings.storage_root),
            )
        session.commit()
    except AnalysisConflict:
        session.rollback()
        raise
    except Exception as exc:
        session.rollback()
        raise AnalysisConflict(f"catalog publish failed: {exc}") from exc

    detail = {
        "mode": mode,
        "app_key": app.key,
        "catalog_version": catalog_version,
        "note": note,
    }
    if allowed_host is not None:
        detail["allowed_host"] = allowed_host
    if override is not None:
        detail["override"] = {"before": override_before, "after": override_after}
    session.add(
        AuditRow(
            actor="management",
            action="analysis.adopt",
            key=analysis.id,
            detail=detail,
        )
    )
    session.commit()

    return {
        "app_key": app.key,
        "status": analysis.status,
        "adopted_mode": mode,
        "catalog_version": catalog_version,
    }


def reject_analysis(session: Session, analysis_id: str, note: str) -> None:
    analysis = session.get(AnalysisRow, analysis_id)
    if analysis is None:
        raise AnalysisConflict("analysis not found")
    if analysis.status not in ("parsed", "saved"):
        raise AnalysisConflict("only parsed or saved analyses can be rejected")
    analysis.status = "rejected"
    session.add(
        AuditRow(
            actor="management",
            action="analysis.reject",
            key=analysis.id,
            detail={"note": note},
        )
    )
    session.commit()
