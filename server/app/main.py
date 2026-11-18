from fastapi import FastAPI

from app.log import configure_logging


def create_app() -> FastAPI:
    configure_logging()
    app = FastAPI(title="winapp-updater-server", version="0.1.0")

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "version": app.version}

    return app


app = create_app()
