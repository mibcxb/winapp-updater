from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope


class SPAStaticFiles(StaticFiles):
    """Static files that fall back to ``index.html`` for client-side routes.

    Paths under ``api/`` are reserved for the management API and never receive
    the SPA fallback, so ``/management/api/*`` keeps returning JSON/401/404
    instead of the app shell.
    """

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            response = await super().get_response(path, scope)
        except HTTPException as exc:
            if exc.status_code == 404 and self._is_spa_route(path):
                return await super().get_response("index.html", scope)
            raise
        if response.status_code == 404 and self._is_spa_route(path):
            return await super().get_response("index.html", scope)
        return response

    @staticmethod
    def _is_spa_route(path: str) -> bool:
        if path == "api" or path.startswith("api/"):
            return False
        # Never fall back for index.html itself: a missing shell is a real 404.
        return path != "index.html"


def mount_management(app: FastAPI, dist_dir: Path) -> None:
    """Serve the built management SPA at ``/management`` when it exists."""
    if (dist_dir / "index.html").is_file():
        app.mount(
            "/management",
            SPAStaticFiles(directory=dist_dir, html=True),
            name="management",
        )
