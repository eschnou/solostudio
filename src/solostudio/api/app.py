"""FastAPI application: JSON API under /api, the built web app at /."""

from __future__ import annotations

import logging
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..config import Settings, get_settings
from ..ops import OpError
from ..pipeline import Studio
from ..store import FilmError, ProjectNotFound
from . import routes_chat, routes_files, routes_jobs, routes_projects, routes_system

log = logging.getLogger("solostudio.api")

WEB_DIST = Path(__file__).resolve().parents[3] / "web" / "dist"

for _ext, _type in {
    ".flac": "audio/flac",
    ".mp4": "video/mp4",
    ".png": "image/png",
    ".yaml": "text/yaml",
    ".js": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
}.items():
    mimetypes.add_type(_type, _ext)


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def create_app(settings: Settings | None = None, studio: Studio | None = None, *, health: bool = True) -> FastAPI:
    settings = settings or get_settings()
    studio = studio or Studio(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await studio.start(health=health)
        log.info("SoloStudio ready: engine=%s home=%s", settings.engine, settings.projects_dir)
        try:
            yield
        finally:
            await app.state.chat.stop_all()
            await studio.stop()

    app = FastAPI(title="SoloStudio", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.studio = studio
    app.state.chat = routes_chat.ChatTurns()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Range", "Accept-Ranges", "Content-Length", "ETag"],
    )

    @app.exception_handler(OpError)
    async def _op_error(_: Request, e: OpError):
        return _error(400, str(e))

    @app.exception_handler(FilmError)
    async def _film_error(_: Request, e: FilmError):
        return _error(400, str(e))

    @app.exception_handler(ProjectNotFound)
    async def _not_found(_: Request, e: ProjectNotFound):
        return _error(404, str(e))

    @app.exception_handler(KeyError)
    async def _key_error(_: Request, e: KeyError):
        return _error(404, str(e.args[0]) if e.args else "Not found")

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, e: StarletteHTTPException):
        detail = e.detail if isinstance(e.detail, str) else str(e.detail)
        return JSONResponse({"error": detail}, status_code=e.status_code, headers=getattr(e, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, e: RequestValidationError):
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'] if p != 'body') or 'body'}: {err['msg']}" for err in e.errors()
        )
        return _error(400, f"Invalid request: {problems}")

    @app.exception_handler(Exception)
    async def _crash(_: Request, e: Exception):
        log.exception("request failed")
        return _error(500, f"{type(e).__name__}: {e}")

    for module in (routes_system, routes_projects, routes_files, routes_jobs, routes_chat):
        app.include_router(module.router)

    _mount_web(app)
    return app


def _mount_web(app: FastAPI) -> None:
    @app.get("/{full_path:path}", include_in_schema=False)
    async def web(full_path: str):
        if full_path.startswith("api/") or full_path == "api":
            return _error(404, f"No route /{full_path}")
        index = WEB_DIST / "index.html"
        if not index.exists():
            return JSONResponse(
                {
                    "app": "SoloStudio API",
                    "hint": "The web app is not built. Run `cd web && npm run dev` (port 5173) "
                    "or `npm run build` to serve it from here.",
                    "api": "/api/system",
                }
            )
        if full_path:
            candidate = (WEB_DIST / full_path).resolve()
            if candidate.is_file() and candidate.is_relative_to(WEB_DIST.resolve()):
                headers = {"Cache-Control": "public, max-age=31536000, immutable"} if full_path.startswith(
                    "assets/"
                ) else {}
                return FileResponse(candidate, headers=headers)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
