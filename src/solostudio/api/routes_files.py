"""Project files (Range requests), title PNGs, clip filmstrips and waveform peaks."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from .deps import StudioDep

router = APIRouter(prefix="/api/projects")

IMMUTABLE = "public, max-age=31536000, immutable"
ASSET_DIRS = {"stills", "clips", "refs", "music", "exports"}


@router.get("/{pid}/files/{path:path}")
async def get_file(s: StudioDep, pid: str, path: str):
    d = s.project_dir(pid).resolve()
    parts = path.split("/")
    if not path or any(p in ("", ".", "..") or p.startswith(".") for p in parts):
        return JSONResponse({"error": "Invalid path"}, status_code=400)
    target = (d / path).resolve()
    if not target.is_relative_to(d) or not target.is_file():
        return JSONResponse({"error": f"No file '{path}'"}, status_code=404)
    headers = {"Cache-Control": IMMUTABLE if parts[0] in ASSET_DIRS else "no-cache"}
    return FileResponse(target, headers=headers)


@router.get("/{pid}/titles/{name}")
async def get_title(s: StudioDep, pid: str, name: str, request: Request):
    title_id = name.removesuffix(".png")
    path = await s.title_png(pid, title_id)
    etag = f'"{path.stem}"'
    headers = {"ETag": etag, "Cache-Control": "no-cache"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return FileResponse(path, media_type="image/png", headers=headers)


@router.get("/{pid}/strip/{asset_id}")
async def get_strip(s: StudioDep, pid: str, asset_id: str):
    path = await s.strip(pid, asset_id)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": IMMUTABLE})


@router.get("/{pid}/peaks/{asset_id}")
async def get_peaks(s: StudioDep, pid: str, asset_id: str):
    data = await s.peaks(pid, asset_id)
    return JSONResponse(data, headers={"Cache-Control": IMMUTABLE})
