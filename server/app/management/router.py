import hmac
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.llm import OpenAiCompatibleClient
from app.management.auth import (
    LoginLimiter,
    client_ip,
    new_csrf,
    sign_session,
    verify_password,
    verify_session,
)
from app.models import AuditRow
from app.runtime_settings import (
    RuntimeSettingsError,
    get_runtime_version,
    load_effective_settings,
    masked_settings,
    save_runtime_settings,
)
from app.search import BingSearch, FakeSearch

COOKIE_NAME = "winapp_management"
COOKIE_PATH = "/management"
SESSION_MAX_AGE = 43200
UNCHANGED_SECRET = "__unchanged__"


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
        if not settings.session_secret:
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
        if (
            not isinstance(expected, str)
            or not provided
            or not hmac.compare_digest(provided, expected)
        ):
            raise HTTPException(status_code=403, detail="invalid csrf token")

    @router.post("/login")
    def login(body: LoginBody, request: Request, response: Response) -> dict:
        settings = get_settings()
        if not settings.management_ui_password_hash or not settings.session_secret:
            raise HTTPException(status_code=503, detail="management console disabled")
        ip = client_ip(request)
        if not limiter.allow(ip):
            raise HTTPException(status_code=429, detail="too many login attempts")
        if not verify_password(body.password, settings.management_ui_password_hash):
            limiter.record_failure(ip)
            raise HTTPException(status_code=401, detail="invalid password")
        limiter.record_success(ip)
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
            api_key = effective.search_api_key
        else:
            api_key = body.api_key

        try:
            if provider == "fake":
                search = FakeSearch()
            elif provider == "bing":
                search = BingSearch(api_key)
            else:
                raise ValueError(f"unsupported search provider: {provider}")
            hits = search.search("winapp-updater", 3)
            ok, count, error = True, len(hits), None
        except Exception as exc:  # noqa: BLE001 - surface any provider failure
            ok, count = False, 0
            error = str(exc)
            if api_key:
                error = error.replace(api_key, "***")
        return {"ok": ok, "count": count, "error": error}

    router.require_session = require_session
    router.require_csrf = require_csrf
    return router
