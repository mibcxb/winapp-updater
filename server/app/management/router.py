import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from app.management.auth import (
    LoginLimiter,
    client_ip,
    new_csrf,
    sign_session,
    verify_password,
    verify_session,
)

COOKIE_NAME = "winapp_management"
COOKIE_PATH = "/management"
SESSION_MAX_AGE = 43200


class LoginBody(BaseModel):
    password: str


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

    router.require_session = require_session
    router.require_csrf = require_csrf
    return router
