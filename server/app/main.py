from __future__ import annotations

from fastapi import FastAPI
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.api import build_router
from app.config import Settings
from app.db import init_db, make_engine
from app.log import configure_logging


def create_app(
    engine: Engine | None = None,
    admin_token: str | None = None,
    storage_root: str | None = None,
) -> FastAPI:
    configure_logging()
    settings = Settings.from_env()
    if admin_token is not None:
        settings = Settings(**{**settings.__dict__, "admin_token": admin_token})
    if storage_root:
        settings = Settings(**{**settings.__dict__, "storage_root": storage_root})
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
        return {"status": "ok", "version": app.version}

    app.include_router(build_router(get_session, lambda: settings))
    return app
