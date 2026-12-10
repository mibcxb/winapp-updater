import base64
import binascii
import hmac
import secrets
import time
from datetime import timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from nacl.exceptions import CryptoError
from nacl.signing import SigningKey
from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.api import _validate_override_patch
from app.app_filter import FilterListError, load_filter, save_filter
from app.evidence import purge_evidence
from app.jobs import enqueue
from app.llm import OpenAiCompatibleClient
from app.management.analysis import (
    AnalysisConflict,
    adopt_analysis,
    create_analysis,
    get_analysis,
    list_analyses,
    reject_analysis,
)
from app.management.apps import (
    APP_STATUSES,
    AppExistsError,
    AppValidationError,
    batch_refresh,
    create_app_row,
    update_app_fields,
)
from app.management.auth import (
    LoginLimiter,
    client_ip,
    new_csrf,
    sign_session,
    verify_password,
    verify_session,
)
from app.management.storage import storage_stats
from app.models import (
    AppRow,
    AuditRow,
    EvidenceRow,
    JobRow,
    KeywordResearchRow,
    OverrideRow,
    PublishRunRow,
    ReleaseRow,
    SiteRequestRow,
    utcnow,
)
from app.publish import LocalStorage, publish_catalog
from app.runtime_settings import (
    RuntimeSettingsError,
    get_runtime_version,
    load_effective_settings,
    masked_settings,
    save_runtime_settings,
)
from app.search import BraveSearch, DeepSeekSearch, FakeSearch, FallbackSearch
from app.site_requests import approve_request, reject_request

COOKIE_NAME = "winapp_management"
COOKIE_PATH = "/management"
SESSION_MAX_AGE = 43200
UNCHANGED_SECRET = "__unchanged__"

EVIDENCE_MEDIA_TYPES = {
    ".png": "image/png",
    ".json": "application/json",
    # Captured HTML is attacker-influenced: never serve it as executable
    # text/html on the management origin.
    ".html": "text/plain; charset=utf-8",
}


class LoginBody(BaseModel):
    password: str


class LlmTestRequest(BaseModel):
    base_url: str | None = None
    api_key: str | None = None
    model: str | None = None
    timeout_s: float | None = None


class SearchTestRequest(BaseModel):
    provider: str | None = None
    api_key: str | None = None


class AppCreateRequest(BaseModel):
    key: str
    display_name: str
    official_site: str
    download_page: str | None = None
    aliases: list[str] | None = None
    publisher_names: list[str] | None = None
    product_names: list[str] | None = None
    exe_names: list[str] | None = None


class AppUpdateRequest(BaseModel):
    status: str | None = None
    tier: str | None = None


class OverridePutRequest(BaseModel):
    patch: dict
    note: str = ""


class AppBatchRequest(BaseModel):
    keys: list[str]
    action: str
    status: str | None = None
    tier: str | None = None


class AnalysisCreateRequest(BaseModel):
    target_type: str
    app_key: str | None = None
    url: str | None = None


class AnalysisAdoptRequest(BaseModel):
    mode: str
    note: str = ""
    allow_host: bool = False
    app_key: str | None = None


class AnalysisRejectRequest(BaseModel):
    note: str = ""


class SiteRequestNoteBody(BaseModel):
    note: str = ""


class PublishBody(BaseModel):
    force: bool = False
    note: str = ""


class PurgeEvidenceBody(BaseModel):
    all: bool = False
    older_than_days: int | None = None


class PruneReleasesBody(BaseModel):
    keep: int = 5


class PurgeJobsBody(BaseModel):
    older_than_days: int = 30
    statuses: list[str] = ["done", "failed"]


class PurgeAuditBody(BaseModel):
    older_than_days: int = 90


def build_management_router(get_session, get_settings) -> APIRouter:
    """Build the management API router.

    The session dependencies are created here so they can read the current
    settings (and share one in-process login limiter); they are also attached
    to the returned router for later management tasks to reuse.
    """
    router = APIRouter(prefix="/management/api", tags=["management"])
    limiter = LoginLimiter(max_failures=5, window_s=300, lock_s=300)

    def require_session(request: Request) -> dict:
        settings = get_settings()
        if not settings.management_ui_password_hash or not settings.session_secret:
            raise HTTPException(status_code=401, detail="not authenticated")
        token = request.cookies.get(COOKIE_NAME)
        claims = verify_session(token, settings.session_secret) if token else None
        if claims is None:
            raise HTTPException(status_code=401, detail="not authenticated")
        return claims

    def session_dep() -> Session:
        gen = get_session()
        session = next(gen)
        try:
            yield session
        finally:
            gen.close()

    def require_csrf(
        request: Request,
        claims: Annotated[dict, Depends(require_session)],
    ) -> None:
        expected = claims.get("csrf")
        provided = request.headers.get("X-CSRF-Token")
        if not isinstance(expected, str) or not provided:
            raise HTTPException(status_code=403, detail="invalid csrf token")
        try:
            expected_bytes = expected.encode("ascii")
            provided_bytes = provided.encode("ascii")
        except UnicodeEncodeError as exc:
            raise HTTPException(status_code=403, detail="invalid csrf token") from exc
        if not hmac.compare_digest(provided_bytes, expected_bytes):
            raise HTTPException(status_code=403, detail="invalid csrf token")

    @router.post("/login")
    def login(
        body: LoginBody,
        request: Request,
        response: Response,
        session: Annotated[Session, Depends(session_dep)],
    ) -> dict:
        settings = get_settings()
        if not settings.management_ui_password_hash or not settings.session_secret:
            raise HTTPException(status_code=503, detail="management console disabled")
        ip = client_ip(request)
        if not limiter.allow(ip):
            raise HTTPException(status_code=429, detail="too many login attempts")
        if not verify_password(body.password, settings.management_ui_password_hash):
            limiter.record_failure(ip)
            session.add(
                AuditRow(
                    actor="anonymous",
                    action="login_failed",
                    detail={"ip": ip, "reason": "bad_password"},
                )
            )
            session.commit()
            raise HTTPException(status_code=401, detail="invalid password")
        limiter.record_success(ip)
        session.add(
            AuditRow(
                actor="management",
                action="login",
                detail={"ip": ip},
            )
        )
        session.commit()
        token = sign_session(
            {"sub": "management", "csrf": new_csrf()}, settings.session_secret
        )
        response.set_cookie(
            COOKIE_NAME,
            token,
            httponly=True,
            secure=request.url.scheme == "https",
            samesite="lax",
            path=COOKIE_PATH,
            max_age=SESSION_MAX_AGE,
        )
        return {"ok": True}

    @router.get("/session")
    def session(
        claims: Annotated[dict, Depends(require_session)],
    ) -> dict:
        return {
            "authenticated": True,
            "csrf_token": claims["csrf"],
            "expires_at": claims["exp"],
        }

    @router.post("/logout")
    def logout(
        response: Response,
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)
        return {"ok": True}

    def _analysis_detail(row) -> dict:
        return {
            "id": row.id,
            "target_type": row.target_type,
            "app_key": row.app_key,
            "url": row.url,
            "status": row.status,
            "adopted_mode": row.adopted_mode,
            "result": row.result,
            "error": row.error,
            "job_id": row.job_id,
            "created_at": row.created_at,
        }

    @router.get("/analyses")
    def analyses_list(
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[dict, Depends(require_session)],
        status: str | None = None,
        limit: int = Query(100, ge=1),
    ) -> dict:
        rows = list_analyses(session, status=status, limit=limit)
        return {"items": [_analysis_detail(row) for row in rows]}

    @router.post("/analyses")
    def analyses_create(
        body: AnalysisCreateRequest,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        try:
            row = create_analysis(
                session,
                target_type=body.target_type,
                app_key=body.app_key,
                url=body.url,
            )
        except AnalysisConflict as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"id": row.id, "status": row.status}

    @router.get("/analyses/{analysis_id}")
    def analyses_get(
        analysis_id: str,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[dict, Depends(require_session)],
    ) -> dict:
        row = get_analysis(session, analysis_id)
        if row is None:
            raise HTTPException(status_code=404, detail="not found")
        return _analysis_detail(row)

    @router.post("/analyses/{analysis_id}/adopt")
    def analyses_adopt(
        analysis_id: str,
        body: AnalysisAdoptRequest,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        settings = load_effective_settings(session, get_settings())
        try:
            return adopt_analysis(
                session,
                analysis_id,
                mode=body.mode,
                note=body.note,
                allow_host=body.allow_host,
                settings=settings,
                app_key=body.app_key,
            )
        except AnalysisConflict as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/analyses/{analysis_id}/reject")
    def analyses_reject(
        analysis_id: str,
        body: AnalysisRejectRequest,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        try:
            reject_analysis(session, analysis_id, body.note)
        except AnalysisConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True}

    @router.get("/settings")
    def settings_get(
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[dict, Depends(require_session)],
    ) -> dict:
        env = get_settings()
        return {
            "settings": masked_settings(session, env),
            "version": get_runtime_version(session),
        }

    @router.get("/filter-list")
    def get_management_filter_list(
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[dict, Depends(require_session)],
    ) -> dict:
        return load_filter(session)

    @router.put("/filter-list")
    def put_management_filter_list(
        body: dict,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[str, Depends(require_csrf)],
    ) -> dict:
        try:
            row = save_filter(session, body, updated_by="management")
        except FilterListError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        session.add(
            AuditRow(
                actor="management",
                action="filter_list.update",
                detail={"version": row.version},
            )
        )
        session.commit()
        return {"version": row.version}

    @router.put("/settings")
    def settings_put(
        patch: dict,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        env = get_settings()
        # Added before the save so the audit and the update commit together.
        session.add(
            AuditRow(
                actor="management",
                action="settings.update",
                detail={"keys": sorted(patch)},
            )
        )
        try:
            row = save_runtime_settings(
                session, patch, updated_by="management", env=env
            )
        except RuntimeSettingsError as exc:
            session.rollback()
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"version": row.version}

    @router.post("/settings/test-llm")
    def test_llm(
        body: LlmTestRequest,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        env = get_settings()
        effective = load_effective_settings(session, env)
        base_url = body.base_url if body.base_url is not None else effective.llm_base_url
        model = body.model if body.model is not None else effective.llm_model
        timeout_s = (
            body.timeout_s if body.timeout_s is not None else effective.llm_timeout_s
        )
        if not body.api_key or body.api_key == UNCHANGED_SECRET:
            api_key = effective.llm_api_key
        else:
            api_key = body.api_key

        started = time.monotonic()
        try:
            client = OpenAiCompatibleClient(base_url, api_key, model, timeout_s)
            client.complete_json("只输出 JSON", "ping", {})
            ok, error = True, None
        except Exception as exc:  # noqa: BLE001 - surface any provider failure
            ok = False
            error = str(exc)
            if api_key:
                error = error.replace(api_key, "***")
        latency_ms = int((time.monotonic() - started) * 1000)
        return {"ok": ok, "latency_ms": latency_ms, "error": error}

    @router.post("/settings/test-search")
    def test_search(
        body: SearchTestRequest,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        env = get_settings()
        effective = load_effective_settings(session, env)
        provider = (
            body.provider if body.provider is not None else effective.search_provider
        )
        if not body.api_key or body.api_key == UNCHANGED_SECRET:
            supplied_key = ""
        else:
            supplied_key = body.api_key
        api_key = supplied_key or effective.search_api_key
        used_key = api_key

        try:
            if provider == "fake":
                search = FakeSearch()
            elif provider == "deepseek":
                used_key = supplied_key or effective.llm_api_key
                search = DeepSeekSearch(used_key)
            elif provider == "brave":
                search = BraveSearch(api_key)
            elif provider == "auto":
                providers = []
                if effective.llm_api_key:
                    providers.append(DeepSeekSearch(effective.llm_api_key))
                if api_key:
                    providers.append(BraveSearch(api_key))
                if not providers:
                    raise ValueError(
                        "auto search requires LLM API key or Search API key"
                    )
                search = FallbackSearch(providers)
            else:
                raise ValueError(f"unsupported search provider: {provider}")
            hits = search.search("winapp-updater", 3)
            ok, count, error = True, len(hits), None
        except Exception as exc:  # noqa: BLE001 - surface any provider failure
            ok, count = False, 0
            error = str(exc)
            if used_key:
                error = error.replace(used_key, "***")
        return {"ok": ok, "count": count, "error": error}

    def _app_detail(session: Session, app: AppRow) -> dict:
        override = session.get(OverrideRow, app.key)
        history = session.scalars(
            select(ReleaseRow)
            .where(ReleaseRow.key == app.key)
            .order_by(ReleaseRow.id.desc())
            .limit(10)
        ).all()
        return {
            "key": app.key,
            "display_name": app.display_name,
            "status": app.status,
            "tier": app.tier,
            "official_site": app.official_site,
            "official_hosts": app.official_hosts,
            "download_page": app.download_page,
            "aliases": app.aliases,
            "publisher_names": app.publisher_names,
            "product_names": app.product_names,
            "exe_names": app.exe_names,
            "fail_streak": app.fail_streak,
            "last_run_at": app.last_run_at,
            "updated_at": app.updated_at,
            "override": (
                {"patch": override.patch, "note": override.note}
                if override is not None
                else None
            ),
            "history": [
                {
                    "version": release.version,
                    "consecutive_hits": release.consecutive_hits,
                    "verified_at": release.verified_at,
                    "published": release.published,
                }
                for release in history
            ],
        }

    @router.get("/dashboard")
    def dashboard(
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[dict, Depends(require_session)],
    ) -> dict:
        env = get_settings()
        status_counts = dict(
            session.execute(
                select(AppRow.status, func.count()).group_by(AppRow.status)
            ).all()
        )
        job_counts = dict(
            session.execute(
                select(JobRow.status, func.count()).group_by(JobRow.status)
            ).all()
        )
        last_publish = session.scalar(
            select(PublishRunRow).order_by(PublishRunRow.id.desc()).limit(1)
        )
        return {
            "apps_total": sum(status_counts.values()),
            "by_status": {
                status: status_counts.get(status, 0) for status in APP_STATUSES
            },
            "jobs": {
                status: job_counts.get(status, 0)
                for status in ("queued", "running", "failed")
            },
            "last_publish": (
                {
                    "version": last_publish.catalog_version,
                    "created_at": last_publish.created_at,
                    "stats": last_publish.stats,
                }
                if last_publish is not None
                else None
            ),
            "storage": storage_stats(env),
            "settings_version": get_runtime_version(session),
        }

    @router.get("/apps")
    def list_apps(
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[dict, Depends(require_session)],
        status: str | None = None,
        q: str | None = None,
        page: int = Query(1, ge=1),
        size: int = Query(50, ge=1, le=200),
    ) -> dict:
        stmt = select(AppRow)
        if status:
            stmt = stmt.where(AppRow.status == status)
        if q:
            like = f"%{q}%"
            stmt = stmt.where(
                or_(AppRow.display_name.ilike(like), AppRow.key.ilike(like))
            )
        total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = session.scalars(
            stmt.order_by(AppRow.key).offset((page - 1) * size).limit(size)
        ).all()
        return {
            "total": total,
            "items": [
                {
                    "key": row.key,
                    "display_name": row.display_name,
                    "status": row.status,
                    "official_site": row.official_site,
                    "updated_at": row.updated_at,
                    "last_run_at": row.last_run_at,
                    "fail_streak": row.fail_streak,
                }
                for row in rows
            ],
        }

    @router.get("/apps/{key:path}")
    def get_app(
        key: str,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[dict, Depends(require_session)],
    ) -> dict:
        app = session.get(AppRow, key)
        if app is None:
            raise HTTPException(status_code=404, detail="not found")
        return _app_detail(session, app)

    @router.post("/apps")
    def create_app(
        body: AppCreateRequest,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        try:
            app = create_app_row(
                session,
                key=body.key,
                display_name=body.display_name,
                official_site=body.official_site,
                download_page=body.download_page,
                aliases=body.aliases,
                publisher_names=body.publisher_names,
                product_names=body.product_names,
                exe_names=body.exe_names,
            )
        except AppExistsError as exc:
            raise HTTPException(status_code=409, detail="key already exists") from exc
        except AppValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _app_detail(session, app)

    @router.patch("/apps/{key:path}")
    def update_app(
        key: str,
        body: AppUpdateRequest,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        if session.get(AppRow, key) is None:
            raise HTTPException(status_code=404, detail="not found")
        try:
            app = update_app_fields(
                session, key, status=body.status, tier=body.tier
            )
        except AppValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _app_detail(session, app)

    @router.post("/apps/{key:path}/refresh")
    def refresh_app(
        key: str,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        if session.get(AppRow, key) is None:
            raise HTTPException(status_code=404, detail="not found")
        job_id = enqueue(session, "refresh_app", key)
        if job_id is None:
            raise HTTPException(status_code=409, detail="job already queued")
        session.add(
            AuditRow(
                actor="management", action="app.refresh", key=key, detail={}
            )
        )
        session.commit()
        return {"job_id": job_id}

    @router.post("/apps/{key:path}/hash")
    def hash_release(
        key: str,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        if session.get(AppRow, key) is None:
            raise HTTPException(status_code=404, detail="not found")
        release = session.scalar(
            select(ReleaseRow)
            .where(ReleaseRow.key == key, ReleaseRow.published.is_(True))
            .order_by(ReleaseRow.id.desc())
            .limit(1)
        )
        if release is None:
            raise HTTPException(status_code=409, detail="no published release")
        download = release.download or {}
        if (
            download.get("type") != "direct"
            or not download.get("url")
            or download.get("sha256")
        ):
            raise HTTPException(
                status_code=409, detail="release already has a hash or is not direct"
            )
        job_id = enqueue(session, "hash_release", key)
        if job_id is None:
            raise HTTPException(status_code=409, detail="hash job already queued")
        session.add(
            AuditRow(actor="management", action="app.hash", key=key, detail={})
        )
        session.commit()
        return {"job_id": job_id}

    @router.post("/apps/{key:path}/probe")
    def probe_version(
        key: str,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        if session.get(AppRow, key) is None:
            raise HTTPException(status_code=404, detail="not found")
        job_id = enqueue(session, "probe_release", key)
        if job_id is None:
            raise HTTPException(status_code=409, detail="probe job already queued")
        session.add(
            AuditRow(actor="management", action="app.probe", key=key, detail={})
        )
        session.commit()
        return {"job_id": job_id}

    @router.put("/apps/{key:path}/override")
    def put_override(
        key: str,
        body: OverridePutRequest,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        app = session.get(AppRow, key)
        if app is None:
            raise HTTPException(status_code=404, detail="not found")
        if not body.note or not body.note.strip():
            raise HTTPException(status_code=400, detail="note is required")
        _validate_override_patch(app, body.patch)
        row = session.get(OverrideRow, key) or OverrideRow(key=key)
        row.patch = body.patch
        row.note = body.note
        row.updated_by = "management"
        session.add(row)
        session.add(
            AuditRow(
                actor="management",
                action="override.put",
                key=key,
                detail={"patch": body.patch},
            )
        )
        session.commit()
        return {"ok": True}

    @router.delete("/apps/{key:path}/override")
    def delete_override(
        key: str,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        row = session.get(OverrideRow, key)
        if row is not None:
            session.delete(row)
            session.add(
                AuditRow(
                    actor="management", action="override.delete", key=key
                )
            )
            session.commit()
        return {"ok": True}

    @router.post("/apps/batch")
    def batch_apps(
        body: AppBatchRequest,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        if body.action == "refresh":
            updated = batch_refresh(session, body.keys)
        elif body.action == "status":
            if body.status not in APP_STATUSES:
                raise HTTPException(
                    status_code=400,
                    detail="status must be one of active, landing, stale, unresolved",
                )
            updated = 0
            for key in body.keys:
                if session.get(AppRow, key) is None:
                    continue
                update_app_fields(session, key, status=body.status)
                updated += 1
        elif body.action == "tier":
            if not body.tier or not body.tier.strip():
                raise HTTPException(status_code=400, detail="tier is required")
            updated = 0
            for key in body.keys:
                if session.get(AppRow, key) is None:
                    continue
                update_app_fields(session, key, tier=body.tier)
                updated += 1
        else:
            raise HTTPException(status_code=400, detail="unsupported batch action")
        session.add(
            AuditRow(
                actor="management",
                action="app.batch",
                detail={
                    "action": body.action,
                    "keys": body.keys,
                    "updated": updated,
                },
            )
        )
        session.commit()
        return {"updated": updated}

    job_types = {
        "refresh_app": (
            "刷新应用",
            "重新抓取官网，提取版本与下载链接并走过门控",
        ),
        "discover_site": ("发现官网", "通过搜索为未解析的应用寻找官网"),
        "extract_release": ("提取版本", "抓取官网页面，提取版本号和下载链接"),
        "hash_release": ("补算哈希", "为已发布版本补算安装包 SHA-256"),
        "parse_site_request": ("解析用户提交", "抓取并解析用户提交的官网页面"),
        "analyze_site": ("AI 分析", "对指定网站执行 AI 分析并生成分析结果"),
        "keyword_research": ("关键词研究", "夜间批量搜索关键词并生成官网候选"),
        "expire_stale": ("过期清理", "把长期未更新的应用标记为过期"),
        "publish": ("发布目录", "重新生成并发布签名目录"),
    }

    def _job_type(job_type: str) -> tuple[str, str]:
        return job_types.get(job_type, (job_type, ""))

    def _job_result(job: JobRow) -> dict:
        payload = job.payload if isinstance(job.payload, dict) else {}
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    def _job_summary(job: JobRow) -> str:
        result = _job_result(job)
        message = result.get("message")
        if isinstance(message, str) and message:
            return message
        if job.error:
            return job.error.splitlines()[0][:160]
        if job.status == "queued":
            return "等待执行"
        if job.status == "running":
            return "执行中"
        if job.status == "failed":
            return "执行失败"
        return "已完成"

    def _job_item(job: JobRow, app: AppRow | None) -> dict:
        label, description = _job_type(job.type)
        payload = job.payload if isinstance(job.payload, dict) else {}
        return {
            "id": job.id,
            "type": job.type,
            "type_label": label,
            "type_description": description,
            "key": job.key,
            "app_name": app.display_name if app is not None else None,
            "status": job.status,
            "attempts": job.attempts,
            "error": job.error,
            "summary": _job_summary(job),
            "run_after": job.run_after,
            "created_at": job.created_at,
            "finished_at": payload.get("finished_at"),
            "duration_ms": payload.get("duration_ms"),
        }

    def _app_map(session: Session, jobs: list[JobRow]) -> dict[str, AppRow]:
        keys = {job.key for job in jobs if job.key != "__maintenance__"}
        if not keys:
            return {}
        return {
            app.key: app
            for app in session.scalars(select(AppRow).where(AppRow.key.in_(keys)))
        }

    @router.get("/jobs")
    def list_jobs(
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[dict, Depends(require_session)],
        status: str | None = None,
        type: str | None = None,
        key: str | None = None,
    ) -> dict:
        stmt = select(JobRow).order_by(JobRow.id.desc()).limit(200)
        if status:
            stmt = stmt.where(JobRow.status == status)
        if type:
            stmt = stmt.where(JobRow.type == type)
        if key:
            stmt = stmt.where(JobRow.key == key)
        jobs = session.scalars(stmt).all()
        apps = _app_map(session, jobs)
        return {"items": [_job_item(job, apps.get(job.key)) for job in jobs]}

    @router.get("/jobs/{job_id}")
    def get_job(
        job_id: int,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[dict, Depends(require_session)],
    ) -> dict:
        job = session.get(JobRow, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="not found")
        app = (
            None
            if job.key == "__maintenance__"
            else session.get(AppRow, job.key)
        )
        release = (
            None
            if app is None
            else session.scalar(
                select(ReleaseRow)
                .where(ReleaseRow.key == app.key)
                .order_by(ReleaseRow.id.desc())
                .limit(1)
            )
        )
        evidence_count = (
            session.scalar(
                select(func.count())
                .select_from(EvidenceRow)
                .where(EvidenceRow.job_id == job.id)
            )
            or 0
        )
        label, description = _job_type(job.type)
        payload = job.payload if isinstance(job.payload, dict) else {}
        item = _job_item(job, app)
        item.update(
            {
                "type_description": description,
                "locked_by": job.locked_by,
                "locked_at": job.locked_at,
                "payload": payload,
                "result": _job_result(job),
                "evidence_count": evidence_count,
                "app": (
                    {
                        "key": app.key,
                        "display_name": app.display_name,
                        "status": app.status,
                        "official_site": app.official_site,
                        "last_run_at": app.last_run_at,
                    }
                    if app is not None
                    else None
                ),
                "release": (
                    {
                        "id": release.id,
                        "version": release.version,
                        "published": release.published,
                        "first_seen_at": release.first_seen_at,
                        "verified_at": release.verified_at,
                        "source_url": release.source_url,
                    }
                    if release is not None
                    else None
                ),
            }
        )
        return item

    @router.get("/jobs/{job_id}/evidence")
    def job_evidence(
        job_id: int,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[dict, Depends(require_session)],
    ) -> dict:
        if session.get(JobRow, job_id) is None:
            raise HTTPException(status_code=404, detail="not found")
        rows = session.scalars(
            select(EvidenceRow).where(EvidenceRow.job_id == job_id)
        ).all()
        return {
            "items": [
                {
                    "id": row.id,
                    "kind": row.kind,
                    "url": row.url,
                    "sha256": row.sha256,
                }
                for row in rows
            ]
        }

    @router.get("/evidence/{evidence_id}")
    def serve_evidence(
        evidence_id: int,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[dict, Depends(require_session)],
    ):
        row = session.get(EvidenceRow, evidence_id)
        if row is None:
            raise HTTPException(status_code=404, detail="not found")
        base = Path(get_settings().evidence_dir).resolve()
        path = Path(row.path).resolve()
        if not path.is_relative_to(base) or not path.is_file():
            raise HTTPException(status_code=404, detail="not found")
        media_type = EVIDENCE_MEDIA_TYPES.get(
            path.suffix.lower(), "application/octet-stream"
        )
        return FileResponse(path, media_type=media_type)

    @router.get("/site-requests")
    def list_site_requests(
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[dict, Depends(require_session)],
        status: str | None = None,
    ) -> dict:
        stmt = (
            select(SiteRequestRow)
            .order_by(SiteRequestRow.created_at.desc())
            .limit(100)
        )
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

    @router.post("/site-requests/{request_id}/approve")
    def approve_site_request(
        request_id: str,
        body: SiteRequestNoteBody,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        return approve_request(session, request_id, body.note, actor="management")

    @router.post("/site-requests/{request_id}/reject")
    def reject_site_request(
        request_id: str,
        body: SiteRequestNoteBody,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        return reject_request(session, request_id, body.note, actor="management")

    @router.post("/publish")
    def publish(
        body: PublishBody,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        settings = get_settings()
        if not settings.signing_key_b64:
            raise HTTPException(
                status_code=400, detail="SIGNING_KEY_B64 not configured"
            )
        try:
            key = SigningKey(base64.b64decode(settings.signing_key_b64))
        except (ValueError, TypeError, binascii.Error, CryptoError) as exc:
            raise HTTPException(
                status_code=400, detail="invalid SIGNING_KEY_B64"
            ) from exc
        version = publish_catalog(
            session,
            key,
            settings.signing_key_id,
            LocalStorage(settings.storage_root),
            force=body.force,
        )
        session.add(
            AuditRow(
                actor="management",
                action="publish",
                detail={
                    "version": version,
                    "force": body.force,
                    "note": body.note,
                },
            )
        )
        session.commit()
        return {"catalog_version": version}

    @router.get("/publish/runs")
    def publish_runs(
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[dict, Depends(require_session)],
    ) -> dict:
        rows = session.scalars(
            select(PublishRunRow).order_by(PublishRunRow.id.desc()).limit(20)
        ).all()
        return {
            "items": [
                {
                    "catalog_version": row.catalog_version,
                    "stats": row.stats,
                    "key_id": row.key_id,
                    "created_at": row.created_at,
                }
                for row in rows
            ]
        }

    @router.post("/maintenance/purge-evidence")
    def purge_evidence_route(
        body: PurgeEvidenceBody,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        if (
            not body.all
            and body.older_than_days is not None
            and body.older_than_days < 1
        ):
            raise HTTPException(
                status_code=400, detail="older_than_days must be at least 1"
            )
        settings = get_settings()
        if body.all:
            retention_days = 0
        elif body.older_than_days is not None:
            retention_days = body.older_than_days
        else:
            retention_days = load_effective_settings(
                session, settings
            ).evidence_retention_days
        removed = purge_evidence(
            session, Path(settings.evidence_dir), utcnow(), retention_days
        )
        session.add(
            AuditRow(
                actor="management",
                action="maintenance.purge_evidence",
                detail={
                    "removed": removed,
                    "all": body.all,
                    "older_than_days": body.older_than_days,
                },
            )
        )
        session.commit()
        return {"removed": removed}

    @router.post("/maintenance/prune-releases")
    def prune_releases(
        body: PruneReleasesBody,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        if not 1 <= body.keep <= 100:
            raise HTTPException(
                status_code=400, detail="keep must be between 1 and 100"
            )
        settings = get_settings()
        removed = LocalStorage(settings.storage_root).prune(body.keep)
        session.add(
            AuditRow(
                actor="management",
                action="maintenance.prune_releases",
                detail={"removed": removed, "keep": body.keep},
            )
        )
        session.commit()
        return {"removed": removed}

    @router.post("/maintenance/purge-jobs")
    def purge_jobs(
        body: PurgeJobsBody,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        invalid = [status for status in body.statuses if status not in ("done", "failed")]
        if invalid:
            raise HTTPException(
                status_code=400, detail="statuses may only contain done and failed"
            )
        if body.older_than_days < 1:
            raise HTTPException(
                status_code=400, detail="older_than_days must be at least 1"
            )
        settings = get_settings()
        cutoff = utcnow() - timedelta(days=body.older_than_days)
        jobs = session.scalars(
            select(JobRow).where(
                JobRow.status.in_(body.statuses), JobRow.created_at < cutoff
            )
        ).all()
        job_ids = [job.id for job in jobs]
        if job_ids:
            evidence_rows = session.scalars(
                select(EvidenceRow).where(EvidenceRow.job_id.in_(job_ids))
            ).all()
            base = Path(settings.evidence_dir).resolve()
            for row in evidence_rows:
                path = Path(row.path)
                if not path.is_absolute():
                    path = base / path
                try:
                    resolved = path.resolve()
                except OSError:
                    resolved = None
                if resolved is not None and resolved.is_relative_to(base):
                    try:
                        resolved.unlink(missing_ok=True)
                    except OSError:
                        pass
                session.delete(row)
            for job in jobs:
                session.delete(job)
        session.add(
            AuditRow(
                actor="management",
                action="maintenance.purge_jobs",
                detail={
                    "removed": len(jobs),
                    "older_than_days": body.older_than_days,
                    "statuses": body.statuses,
                },
            )
        )
        session.commit()
        return {"removed": len(jobs)}

    @router.post("/maintenance/purge-audit")
    def purge_audit(
        body: PurgeAuditBody,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[None, Depends(require_csrf)],
    ) -> dict:
        if body.older_than_days < 1:
            raise HTTPException(
                status_code=400, detail="older_than_days must be at least 1"
            )
        cutoff = utcnow() - timedelta(days=body.older_than_days)
        result = session.execute(delete(AuditRow).where(AuditRow.created_at < cutoff))
        removed = result.rowcount or 0
        session.add(
            AuditRow(
                actor="management",
                action="maintenance.purge_audit",
                detail={"removed": removed},
            )
        )
        session.commit()
        return {"removed": removed}

    @router.get("/maintenance/storage")
    def maintenance_storage(
        _: Annotated[dict, Depends(require_session)],
    ) -> dict:
        return storage_stats(get_settings())

    @router.get("/audit")
    def list_audit(
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[dict, Depends(require_session)],
        action: str | None = None,
        key: str | None = None,
        limit: int = Query(200, ge=1),
    ) -> dict:
        stmt = select(AuditRow)
        if action:
            stmt = stmt.where(AuditRow.action == action)
        if key:
            stmt = stmt.where(AuditRow.key == key)
        rows = session.scalars(
            stmt.order_by(AuditRow.id.desc()).limit(min(limit, 200))
        ).all()
        return {
            "items": [
                {
                    "id": row.id,
                    "actor": row.actor,
                    "action": row.action,
                    "key": row.key,
                    "detail": row.detail,
                    "created_at": row.created_at,
                }
                for row in rows
            ]
        }

    @router.get("/keyword-research")
    def list_keyword_research(
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[dict, Depends(require_session)],
        status: str | None = "pending_review",
        limit: int = Query(100, ge=1, le=200),
    ) -> dict:
        stmt = select(KeywordResearchRow)
        if status:
            stmt = stmt.where(KeywordResearchRow.status == status)
        rows = session.scalars(
            stmt.order_by(
                KeywordResearchRow.created_at.desc(), KeywordResearchRow.id.desc()
            ).limit(limit)
        ).all()
        return {"items": [_keyword_research_item(row) for row in rows]}

    @router.get("/keyword-research/{research_id}")
    def get_keyword_research(
        research_id: int,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[dict, Depends(require_session)],
    ) -> dict:
        row = session.get(KeywordResearchRow, research_id)
        if row is None:
            raise HTTPException(404, "not found")
        return _keyword_research_item(row)

    @router.post("/keyword-research/{research_id}/approve")
    def approve_keyword_research(
        research_id: int,
        body: KeywordResearchApprove,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[str, Depends(require_csrf)],
    ) -> dict:
        row = session.get(KeywordResearchRow, research_id)
        if row is None:
            raise HTTPException(404, "not found")
        if row.status != "pending_review":
            raise HTTPException(409, "keyword research is not pending review")
        candidates = row.candidates or []
        if not isinstance(candidates, list) or not (0 <= body.candidate_index < len(candidates)):
            raise HTTPException(400, "invalid candidate index")
        candidate = candidates[body.candidate_index]
        if not isinstance(candidate, dict):
            raise HTTPException(400, "invalid candidate")
        official = candidate.get("official_site")
        if not isinstance(official, str) or not official.startswith("https://"):
            raise HTTPException(400, "candidate official site must be https")
        display_name = str(candidate.get("name") or row.keyword).strip()[:300]
        request_id = secrets.token_hex(16)
        session.add(
            SiteRequestRow(
                id=request_id,
                display_name=display_name,
                publisher=None,
                product_name=display_name,
                exe_name=None,
                version=None,
                url=official,
                status="parsed",
                submitter_hash="keyword-research",
                result={
                    "source_url": official,
                    "download_url": candidate.get("download_page"),
                    "confidence": candidate.get("confidence"),
                    "evidence_quote": candidate.get("reason"),
                },
            )
        )
        session.commit()
        try:
            approved = approve_request(
                session, request_id, body.note or "keyword research", actor="management"
            )
        except HTTPException:
            session.rollback()
            raise
        except Exception as exc:
            session.rollback()
            raise HTTPException(400, f"approval failed: {exc}") from exc
        row.status = "approved"
        row.note = body.note
        row.updated_at = utcnow()
        session.add(
            AuditRow(
                actor="management",
                action="keyword_research.approve",
                key=str(row.id),
                detail={
                    "request_id": request_id,
                    "app_key": approved.get("key"),
                    "candidate_index": body.candidate_index,
                },
            )
        )
        session.commit()
        return {"ok": True, "key": approved.get("key"), "request_id": request_id}

    @router.post("/keyword-research/{research_id}/reject")
    def reject_keyword_research(
        research_id: int,
        body: KeywordResearchReject,
        session: Annotated[Session, Depends(session_dep)],
        _: Annotated[str, Depends(require_csrf)],
    ) -> dict:
        row = session.get(KeywordResearchRow, research_id)
        if row is None:
            raise HTTPException(404, "not found")
        if row.status != "pending_review":
            raise HTTPException(409, "keyword research is not pending review")
        row.status = "rejected"
        row.note = body.note
        row.updated_at = utcnow()
        session.add(
            AuditRow(
                actor="management",
                action="keyword_research.reject",
                key=str(row.id),
                detail={"note": body.note},
            )
        )
        session.commit()
        return {"ok": True}

    router.require_session = require_session
    router.require_csrf = require_csrf
    return router


class KeywordResearchApprove(BaseModel):
    candidate_index: int = 0
    note: str = ""


class KeywordResearchReject(BaseModel):
    note: str = ""


def _keyword_research_item(row: KeywordResearchRow) -> dict:
    return {
        "id": row.id,
        "run_id": row.run_id,
        "keyword": row.keyword,
        "normalized": row.normalized,
        "decision": row.decision,
        "reason": row.reason,
        "queries": row.queries,
        "candidates": row.candidates,
        "status": row.status,
        "note": row.note,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }
