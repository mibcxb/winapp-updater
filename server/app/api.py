from __future__ import annotations

import binascii
import hashlib
import ipaddress
import re
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.catalog_build import registrable_domain
from app.jobs import enqueue
from app.models import (
    AppRow,
    AuditRow,
    EvidenceRow,
    JobRow,
    OverrideRow,
    PublishRunRow,
    ReleaseRow,
    SiteRequestRow,
    utcnow,
)
from app.urlguard import UrlRejected, host_allowed, validate_url

OVERRIDE_FIELDS = {
    "display_name",
    "aliases",
    "match",
    "official_site",
    "download_page",
    "fallback_url",
    "allowed_hosts",
    "status",
    "download",
    "latest",
    "latest_version",
}
OVERRIDE_STATUSES = {"active", "landing", "stale", "unresolved"}
DOWNLOAD_TYPES = {"direct", "landing"}


class OverrideBody(BaseModel):
    patch: dict
    note: str = ""


class SiteRequestBody(BaseModel):
    display_name: str
    url: str
    publisher: str | None = None
    product_name: str | None = None
    exe_name: str | None = None
    version: str | None = None


class SiteRequestNote(BaseModel):
    note: str = ""


def _site_slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:60] or "app"


def _clean_optional(value: str | None, limit: int = 300) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value[:limit] or None


def _validated_submission_url(value: str) -> str:
    try:
        parts = urlsplit(value)
        port = parts.port
        host = parts.hostname
    except ValueError:
        raise HTTPException(400, "invalid url") from None
    if parts.scheme != "https" or not host or parts.username or parts.password:
        raise HTTPException(400, "submitted url must be https")
    if port not in (None, 443):
        raise HTTPException(400, "submitted url port must be 443")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise HTTPException(400, "ip literal is not allowed")
    try:
        validate_url(value, [host])
    except UrlRejected as exc:
        raise HTTPException(400, f"unsafe url: {exc}") from exc
    return host


def _submitter_hash(request: Request) -> str:
    host = request.client.host if request.client else "unknown"
    return hashlib.sha256(host.encode()).hexdigest()[:32]


def _bad_override(detail: str) -> None:
    raise HTTPException(400, detail)


def _validate_override_host(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        _bad_override("host must be a non-empty string")
    host = value.strip().lower().rstrip(".")
    if not host or any(ch in host for ch in "/:@?#\\") or any(ch.isspace() for ch in host):
        _bad_override(f"invalid host: {value!r}")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        _bad_override(f"ip literal not allowed: {host}")
    if "." not in host:
        _bad_override(f"host must be a registrable domain: {host}")
    return host


def _validate_override_url(value: object, field: str, app: AppRow) -> None:
    if not isinstance(value, str) or not value:
        _bad_override(f"{field} must be an https URL")
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
    except ValueError:
        _bad_override(f"{field} is not a valid URL")
    if parts.scheme != "https" or not host or parts.username or parts.password:
        _bad_override(f"{field} must be an https URL with a host")
    if port not in (None, 443):
        _bad_override(f"{field} port must be 443")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        _bad_override(f"{field} must not use an IP literal")
    host = host.lower().rstrip(".")
    # An unresolved app has no trusted hosts yet. The admin may adopt a new
    # official site here; the pipeline persists it only after URL validation.
    if app.official_hosts and not host_allowed(host, app.official_hosts or []):
        _bad_override(f"{field} host is not allowed: {host}")
    try:
        validate_url(value, [host])
    except UrlRejected as exc:
        _bad_override(f"{field} is unsafe: {exc}")


def _url_registrable_domain(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        host = urlsplit(value).hostname
    except ValueError:
        return None
    if not host:
        return None
    domain = registrable_domain(host.lower().rstrip("."))
    return domain or None


def _validate_override_patch(app: AppRow, patch: dict) -> None:
    unknown = set(patch) - OVERRIDE_FIELDS
    if unknown:
        _bad_override(f"unknown override fields: {', '.join(sorted(unknown))}")

    for field in ("official_site", "download_page", "fallback_url"):
        if field in patch:
            _validate_override_url(patch[field], field, app)

    if "allowed_hosts" in patch:
        hosts = patch["allowed_hosts"]
        if (
            not isinstance(hosts, list)
            or not hosts
            or not all(isinstance(host, str) and host for host in hosts)
        ):
            _bad_override("allowed_hosts must be a non-empty list of strings")
        normalized_hosts = []
        for host in hosts:
            normalized = _validate_override_host(host)
            if app.official_hosts and not host_allowed(normalized, app.official_hosts or []):
                _bad_override(f"allowed_hosts entry is not allowed: {host}")
            normalized_hosts.append(normalized)
        patch["allowed_hosts"] = normalized_hosts

    if "status" in patch and patch["status"] not in OVERRIDE_STATUSES:
        _bad_override("status must be one of active, landing, stale, unresolved")

    for field in ("latest", "match"):
        if field in patch and not isinstance(patch[field], dict):
            _bad_override(f"{field} must be an object")

    if "download" in patch:
        download = patch["download"]
        if not isinstance(download, dict):
            _bad_override("download must be an object")
        if "type" in download and download["type"] not in DOWNLOAD_TYPES:
            _bad_override("download.type must be direct or landing")
        if "signature_required" in download and not isinstance(
            download["signature_required"], bool
        ):
            _bad_override("download.signature_required must be a boolean")
        if "url" in download:
            _validate_override_url(download["url"], "download.url", app)

    if not app.official_hosts and "allowed_hosts" not in patch:
        candidates = [
            _url_registrable_domain(patch.get(field))
            for field in ("official_site", "download_page", "fallback_url")
        ]
        download = patch.get("download")
        if isinstance(download, dict):
            candidates.append(_url_registrable_domain(download.get("url")))
        derived = sorted({host for host in candidates if host})
        if derived:
            patch["allowed_hosts"] = [_validate_override_host(host) for host in derived]


def build_router(get_session, get_settings) -> APIRouter:
    router = APIRouter(prefix="/api")

    def auth(x_admin_token: str = Header(default="")) -> None:
        expected = get_settings().admin_token
        if not expected or not secrets.compare_digest(
            x_admin_token.encode("utf-8"), expected.encode("utf-8")
        ):
            raise HTTPException(status_code=401, detail="bad token")

    def session_dep() -> Session:
        gen = get_session()
        session = next(gen)
        try:
            yield session
        finally:
            gen.close()

    @router.post("/site-requests", status_code=202)
    def submit_site_request(
        body: SiteRequestBody,
        request: Request,
        session: Session = Depends(session_dep),
    ):
        display_name = body.display_name.strip()
        if not display_name or len(display_name) > 300:
            raise HTTPException(400, "display_name is required")
        url = body.url.strip()
        if not url or len(url) > 500:
            raise HTTPException(400, "url is required")
        _validated_submission_url(url)

        cfg = get_settings()
        submitter = _submitter_hash(request)
        now = utcnow()
        recent = (
            session.scalar(
                select(func.count())
                .select_from(SiteRequestRow)
                .where(
                    SiteRequestRow.submitter_hash == submitter,
                    SiteRequestRow.created_at >= now - timedelta(hours=1),
                )
            )
            or 0
        )
        if recent >= cfg.site_request_rate_limit:
            raise HTTPException(429, "too many site requests")

        existing = session.scalar(
            select(SiteRequestRow)
            .where(
                SiteRequestRow.submitter_hash == submitter,
                SiteRequestRow.url == url,
                SiteRequestRow.display_name == display_name,
                SiteRequestRow.created_at >= now - timedelta(hours=24),
            )
            .order_by(SiteRequestRow.created_at.desc())
            .limit(1)
        )
        if existing is not None:
            return {"request_id": existing.id, "status": existing.status}

        pending = (
            session.scalar(
                select(func.count())
                .select_from(SiteRequestRow)
                .where(SiteRequestRow.status.in_(("pending", "parsing")))
            )
            or 0
        )
        if pending >= cfg.site_request_max_pending:
            raise HTTPException(503, "site request queue is full")

        request_id = secrets.token_hex(16)
        session.add(
            SiteRequestRow(
                id=request_id,
                display_name=display_name,
                publisher=_clean_optional(body.publisher),
                product_name=_clean_optional(body.product_name),
                exe_name=_clean_optional(body.exe_name),
                version=_clean_optional(body.version, 100),
                url=url,
                status="pending",
                submitter_hash=submitter,
            )
        )
        session.commit()
        enqueue(session, "parse_site_request", f"site-request/{request_id}")
        return {"request_id": request_id, "status": "pending"}

    @router.get("/site-requests/{request_id}")
    def get_site_request(request_id: str, session: Session = Depends(session_dep)):
        row = session.get(SiteRequestRow, request_id)
        if row is None:
            raise HTTPException(404, "not found")
        result = row.result or {}
        summary = (
            {
                key: result.get(key)
                for key in ("version", "source_url", "download_url", "confidence")
            }
            if result
            else None
        )
        return {
            "request_id": row.id,
            "status": row.status,
            "display_name": row.display_name,
            "submitted_url": row.url,
            "created_at": row.created_at,
            "result": summary,
            "error": row.error[:300] if row.status == "failed" and row.error else None,
        }

    @router.get("/apps", dependencies=[Depends(auth)])
    def list_apps(
        status: str | None = None,
        q: str | None = None,
        page: int = 1,
        size: int = 50,
        session: Session = Depends(session_dep),
    ):
        stmt = select(AppRow)
        if status:
            stmt = stmt.where(AppRow.status == status)
        if q:
            like = f"%{q}%"
            stmt = stmt.where(or_(AppRow.display_name.ilike(like), AppRow.key.ilike(like)))
        total = session.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = session.scalars(
            stmt.order_by(AppRow.key).offset((page - 1) * size).limit(size)
        ).all()
        return {
            "total": total,
            "items": [
                {
                    "key": r.key,
                    "display_name": r.display_name,
                    "status": r.status,
                    "official_site": r.official_site,
                    "updated_at": r.updated_at,
                }
                for r in rows
            ],
        }

    @router.get("/apps/{key:path}", dependencies=[Depends(auth)])
    def get_app(key: str, session: Session = Depends(session_dep)):
        app = session.get(AppRow, key)
        if app is None:
            raise HTTPException(404, "not found")
        override = session.get(OverrideRow, key)
        history = session.scalars(
            select(ReleaseRow).where(ReleaseRow.key == key).order_by(ReleaseRow.id.desc()).limit(10)
        ).all()
        return {
            "key": app.key,
            "display_name": app.display_name,
            "status": app.status,
            "official_site": app.official_site,
            "official_hosts": app.official_hosts,
            "download_page": app.download_page,
            "fail_streak": app.fail_streak,
            "override": {"patch": override.patch, "note": override.note} if override else None,
            "history": [
                {
                    "version": r.version,
                    "consecutive_hits": r.consecutive_hits,
                    "verified_at": r.verified_at,
                    "published": r.published,
                }
                for r in history
            ],
        }

    @router.post("/apps/{key:path}/refresh", dependencies=[Depends(auth)])
    def refresh(key: str, session: Session = Depends(session_dep)):
        if session.get(AppRow, key) is None:
            raise HTTPException(404, "not found")
        job_id = enqueue(session, "refresh_app", key)
        if job_id is None:
            raise HTTPException(409, "job already queued")
        return {"job_id": job_id}

    @router.post("/apps/{key:path}/hash", dependencies=[Depends(auth)])
    def backfill_hash(key: str, session: Session = Depends(session_dep)):
        if session.get(AppRow, key) is None:
            raise HTTPException(404, "not found")
        release = session.scalar(
            select(ReleaseRow)
            .where(ReleaseRow.key == key, ReleaseRow.published.is_(True))
            .order_by(ReleaseRow.id.desc())
            .limit(1)
        )
        if release is None:
            raise HTTPException(409, "no published release")
        download = release.download or {}
        if download.get("type") != "direct" or not download.get("url") or download.get("sha256"):
            raise HTTPException(409, "release already has a hash or is not direct")
        job_id = enqueue(session, "hash_release", key)
        if job_id is None:
            raise HTTPException(409, "hash job already queued")
        return {"job_id": job_id}

    @router.put("/apps/{key:path}/override", dependencies=[Depends(auth)])
    def put_override(key: str, body: OverrideBody, session: Session = Depends(session_dep)):
        app = session.get(AppRow, key)
        if app is None:
            raise HTTPException(404, "not found")
        if not body.note or not body.note.strip():
            raise HTTPException(400, "note is required")
        _validate_override_patch(app, body.patch)
        row = session.get(OverrideRow, key) or OverrideRow(key=key)
        row.patch = body.patch
        row.note = body.note
        row.updated_by = "api"
        session.add(row)
        session.add(
            AuditRow(actor="api", action="override.put", key=key, detail={"patch": body.patch})
        )
        session.commit()
        return {"ok": True}

    @router.delete("/apps/{key:path}/override", dependencies=[Depends(auth)])
    def delete_override(key: str, session: Session = Depends(session_dep)):
        row = session.get(OverrideRow, key)
        if row:
            session.delete(row)
            session.add(AuditRow(actor="api", action="override.delete", key=key))
            session.commit()
        return {"ok": True}

    @router.get("/jobs", dependencies=[Depends(auth)])
    def list_jobs(
        status: str | None = None, key: str | None = None, session: Session = Depends(session_dep)
    ):
        stmt = select(JobRow).order_by(JobRow.id.desc()).limit(200)
        if status:
            stmt = stmt.where(JobRow.status == status)
        if key:
            stmt = stmt.where(JobRow.key == key)
        return {
            "items": [
                {
                    "id": j.id,
                    "type": j.type,
                    "key": j.key,
                    "status": j.status,
                    "error": j.error,
                    "attempts": j.attempts,
                }
                for j in session.scalars(stmt)
            ]
        }

    @router.get("/jobs/{job_id}/evidence", dependencies=[Depends(auth)])
    def job_evidence(job_id: int, session: Session = Depends(session_dep)):
        rows = session.scalars(select(EvidenceRow).where(EvidenceRow.job_id == job_id)).all()
        return {
            "items": [
                {"kind": r.kind, "url": r.url, "path": r.path, "sha256": r.sha256} for r in rows
            ]
        }

    @router.post("/publish", dependencies=[Depends(auth)])
    def publish_now(session: Session = Depends(session_dep)):
        import base64

        from nacl.exceptions import CryptoError
        from nacl.signing import SigningKey

        from app.publish import LocalStorage, publish_catalog

        cfg = get_settings()
        if not cfg.signing_key_b64:
            raise HTTPException(400, "SIGNING_KEY_B64 not configured")
        try:
            key = SigningKey(base64.b64decode(cfg.signing_key_b64))
        except (ValueError, TypeError, binascii.Error, CryptoError) as exc:
            raise HTTPException(400, "invalid SIGNING_KEY_B64") from exc
        version = publish_catalog(session, key, cfg.signing_key_id, LocalStorage(cfg.storage_root))
        session.add(AuditRow(actor="api", action="publish", detail={"version": version}))
        session.commit()
        return {"catalog_version": version}

    @router.get("/publish/runs", dependencies=[Depends(auth)])
    def publish_runs(session: Session = Depends(session_dep)):
        rows = session.scalars(select(PublishRunRow).order_by(PublishRunRow.id.desc()).limit(20))
        return {
            "items": [
                {
                    "catalog_version": r.catalog_version,
                    "stats": r.stats,
                    "key_id": r.key_id,
                    "created_at": r.created_at,
                }
                for r in rows
            ]
        }

    @router.get("/site-requests", dependencies=[Depends(auth)])
    def list_site_requests(
        status: str | None = None,
        session: Session = Depends(session_dep),
    ):
        stmt = select(SiteRequestRow).order_by(SiteRequestRow.created_at.desc()).limit(100)
        if status:
            stmt = stmt.where(SiteRequestRow.status == status)
        return {
            "items": [
                {
                    "request_id": row.id,
                    "status": row.status,
                    "display_name": row.display_name,
                    "publisher": row.publisher,
                    "product_name": row.product_name,
                    "exe_name": row.exe_name,
                    "version": row.version,
                    "url": row.url,
                    "result": row.result,
                    "note": row.note,
                    "error": row.error,
                    "created_at": row.created_at,
                }
                for row in session.scalars(stmt)
            ]
        }

    @router.post("/site-requests/{request_id}/approve", dependencies=[Depends(auth)])
    def approve_site_request(
        request_id: str,
        body: SiteRequestNote,
        session: Session = Depends(session_dep),
    ):
        row = session.get(SiteRequestRow, request_id)
        if row is None:
            raise HTTPException(404, "not found")
        if row.status != "parsed":
            raise HTTPException(409, "site request is not parsed")
        result = row.result or {}
        source_url = result.get("source_url") or row.url
        host = _validated_submission_url(source_url)
        root = registrable_domain(host)
        key = f"{_site_slug(row.publisher or 'user')}/{_site_slug(row.product_name or row.display_name)}"[
            :200
        ]

        app = session.get(AppRow, key)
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
        row.note = body.note
        session.add(
            AuditRow(
                actor="api",
                action="site_request.approve",
                key=key,
                detail={"request_id": request_id, "source_url": source_url},
            )
        )
        session.commit()
        enqueue(session, "refresh_app", key)
        return {"ok": True, "request_id": request_id, "key": key}

    @router.post("/site-requests/{request_id}/reject", dependencies=[Depends(auth)])
    def reject_site_request(
        request_id: str,
        body: SiteRequestNote,
        session: Session = Depends(session_dep),
    ):
        row = session.get(SiteRequestRow, request_id)
        if row is None:
            raise HTTPException(404, "not found")
        if row.status in ("approved", "rejected"):
            raise HTTPException(409, "site request is already finalized")
        row.status = "rejected"
        row.note = body.note
        session.add(
            AuditRow(
                actor="api",
                action="site_request.reject",
                key=row.id,
                detail={"request_id": request_id, "note": body.note},
            )
        )
        session.commit()
        return {"ok": True}

    return router
