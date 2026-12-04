from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.api import build_router
from app.config import Settings
from app.db import init_db, make_engine
from app.log import configure_logging
from app.management.router import build_management_router
from app.management.static import mount_management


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

    def get_session():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app = FastAPI(title="winapp-updater-server", version="0.1.0")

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
