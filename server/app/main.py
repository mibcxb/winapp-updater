from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.api import build_router
from app.config import Settings
from app.db import init_db, make_engine
from app.log import configure_logging
from app.management.router import build_management_router
from app.management.static import mount_management
from app.runtime_settings import ensure_runtime_settings

MANAGEMENT_CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'"
)


def _is_management_path(path: str) -> bool:
    return path == "/management" or path.startswith("/management/")


def _is_management_api(path: str) -> bool:
    return path == "/management/api" or path.startswith("/management/api/")


def create_app(
    engine: Engine | None = None,
    admin_token: str | None = None,
    storage_root: str | None = None,
    management_dist: str | Path | None = None,
) -> FastAPI:
    configure_logging()
    settings = Settings.from_env()
    if admin_token is not None:
        settings = Settings(**{**settings.__dict__, "admin_token": admin_token})
    if storage_root:
        settings = Settings(**{**settings.__dict__, "storage_root": storage_root})
    if settings.admin_token == "dev-token":
        raise RuntimeError(
            "ADMIN_TOKEN must not be dev-token; set a strong token or leave it empty to disable admin"
        )
    engine = engine or make_engine(settings.database_url)
    init_db(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    # Seed runtime settings from the API env so the first settings save does not
    # overwrite values configured on the worker with empty defaults.
    with factory() as session:
        ensure_runtime_settings(session, settings)

    def get_session():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app = FastAPI(title="winapp-updater-server", version="1.0.0")

    @app.middleware("http")
    async def management_security_headers(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        if _is_management_path(path):
            response.headers["Content-Security-Policy"] = MANAGEMENT_CSP
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Content-Type-Options"] = "nosniff"
            if _is_management_api(path):
                response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except Exception as exc:
            raise HTTPException(status_code=503, detail="database unavailable") from exc
        if not Path(settings.storage_root).exists():
            raise HTTPException(status_code=503, detail="storage unavailable")
        return {
            "status": "ok",
            "version": app.version,
            "database": "ok",
            "storage": "ok",
        }

    app.include_router(build_router(get_session, lambda: settings))
    app.include_router(build_management_router(get_session, lambda: settings))
    if management_dist is None:
        management_dist = Path(__file__).parent / "management_dist"
    mount_management(app, Path(management_dist))
    return app
