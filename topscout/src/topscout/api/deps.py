"""What the user-facing API routes share: the signed-in user, the Origin check on
state-changing requests, and per-address rate limits (D7).

The session cookie is HttpOnly, Secure and SameSite=Lax, so another site can't send it
with a POST; on top of that, a state-changing request that carries an Origin must come
from the app itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request

from topscout.api.ratelimit import Buckets
from topscout.core import auth
from topscout.core.db import session_scope
from topscout.settings import settings

COOKIE = "ts_session"
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def _limits() -> Buckets:
    s = settings()
    return Buckets(s.auth_burst, s.auth_per_second)


def _reads() -> Buckets:
    # Screenshot reads cost money (about $0.002 each): six, then one per ten minutes, per user.
    return Buckets(6, 1 / 600)


per_address = _limits()
screenshot_reads = _reads()


def reset_limits() -> None:
    global per_address, screenshot_reads
    per_address = _limits()
    screenshot_reads = _reads()


def client_address(request: Request) -> str:
    # Caddy is the only proxy in front of the API and sets X-Forwarded-For.
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else "?")


def throttle(request: Request) -> None:
    wait = per_address.take(client_address(request))
    if wait:
        raise HTTPException(
            429, "Te veel verzoeken, probeer het zo opnieuw.",
            headers={"Retry-After": str(max(1, round(wait)))},
        )  # fmt: skip


def app_origins() -> set[str]:
    public = urlsplit(settings().public_url)
    origins = {f"{public.scheme}://{public.netloc}"}
    if not settings().cookie_secure:  # local development: the Vite dev server
        origins |= {"http://localhost:5173", "http://127.0.0.1:5173"}
    return origins


def same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if request.method in UNSAFE and origin and origin not in app_origins():
        raise HTTPException(403, "cross-site request refused")


@dataclass(frozen=True)
class Viewer:
    """The signed-in user, detached from any database session. Handlers open their own
    `session_scope()`, so a commit always happens before the response is sent."""

    id: int
    email: str
    is_owner: bool
    display_name: str | None


def current_user(request: Request) -> Viewer:
    same_origin(request)
    with session_scope() as session:
        user = auth.session_user(session, request.cookies.get(COOKIE))
        if user is None:
            raise HTTPException(401, "Niet ingelogd.")
        return Viewer(user.id, user.email, user.is_owner, user.display_name)


def owner(user: Viewer = Depends(current_user)) -> Viewer:
    if not user.is_owner:
        raise HTTPException(403, "Alleen voor de beheerder.")
    return user
