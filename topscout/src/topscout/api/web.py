"""The web app, served by the API behind Caddy (same origin, one image).

Shipping the PWA inside the API image means the client and the API it was generated
against always deploy, and roll back, together. Hashed assets are cached for a year;
`index.html` and the service worker are always revalidated, so a deploy is picked up on
the next visit. Any other path that isn't an API route gets `index.html` (client-side
routing). A folder with its own `index.html` (the behind-the-scenes pages, copied in at
`docs/behind-the-scenes/`) is served as a static site. Without a build (development,
tests) the old placeholder page answers `/`.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from topscout.api.home import PAGE
from topscout.settings import settings

router = APIRouter(include_in_schema=False)
# Paths the SPA fallback must never answer: they belong to the API (or don't exist).
RESERVED = ("api/", "admin", "ingest", "healthz", "telegram/")
IMMUTABLE = "public, max-age=31536000, immutable"
REVALIDATE = "no-cache"


@cache
def web_dir() -> Path | None:
    configured = settings().web_dir
    candidates = [Path(configured)] if configured else []
    candidates += [Path("/app/web"), Path(__file__).resolve().parents[4] / "web" / "dist"]
    for path in candidates:
        if (path / "index.html").is_file():
            return path
    return None


def _file(path: Path, cache_control: str) -> FileResponse:
    return FileResponse(path, headers={"Cache-Control": cache_control})


@router.get("/{path:path}")
def spa(path: str) -> Response:
    if path.startswith(RESERVED):
        raise HTTPException(404, "Not Found")
    root = web_dir()
    if root is None:
        if path in ("", "index.html"):
            return HTMLResponse(PAGE, headers={"Cache-Control": "public, max-age=300"})
        raise HTTPException(404, "Not Found")
    if path:
        target = (root / path).resolve()
        if target.is_relative_to(root.resolve()) and target.is_file():
            hashed = path.startswith("assets/")
            return _file(target, IMMUTABLE if hashed else REVALIDATE)
        if target.is_relative_to(root.resolve()) and (target / "index.html").is_file():
            # A static site inside the web root (docs/behind-the-scenes/): its index, behind
            # a trailing slash so the site's relative links resolve.
            if not path.endswith("/"):
                return RedirectResponse(f"/{path}/", status_code=308)
            return _file(target / "index.html", REVALIDATE)
        if path.startswith("assets/") or "." in path.rsplit("/", 1)[-1]:
            raise HTTPException(404, "Not Found")  # a missing file, not a client route
    return _file(root / "index.html", REVALIDATE)
