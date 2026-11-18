from __future__ import annotations

import binascii

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.jobs import enqueue
from app.models import AppRow, AuditRow, EvidenceRow, JobRow, OverrideRow, PublishRunRow, ReleaseRow


class OverrideBody(BaseModel):
    patch: dict
    note: str = ""


def build_router(get_session, get_settings) -> APIRouter:
    router = APIRouter(prefix="/api")

    def auth(x_admin_token: str = Header(default="")) -> None:
        expected = get_settings().admin_token
        if not expected or x_admin_token != expected:
            raise HTTPException(status_code=401, detail="bad token")

    def session_dep() -> Session:
        gen = get_session()
        session = next(gen)
        try:
            yield session
        finally:
            gen.close()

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

    @router.put("/apps/{key:path}/override", dependencies=[Depends(auth)])
    def put_override(key: str, body: OverrideBody, session: Session = Depends(session_dep)):
        if session.get(AppRow, key) is None:
            raise HTTPException(404, "not found")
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

    return router
