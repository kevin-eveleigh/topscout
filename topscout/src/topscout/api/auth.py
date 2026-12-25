"""Sign-in routes (T7): request a magic link, use it, sign out, and look up an invite.

`/api/auth/request` answers the same way whether or not the address is known, so it
can't be used to find out who has an account; an unknown address becomes an access
request for the owner. A link is emailed; opening it shows the web app's verify page,
which posts the token here.
"""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from topscout import mail
from topscout.api.deps import COOKIE, client_address, same_origin, throttle
from topscout.core import auth
from topscout.core.db import session_scope
from topscout.settings import settings

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LinkRequest(BaseModel):
    email: str = Field(max_length=254)
    invite: str | None = Field(default=None, max_length=32)


class Sent(BaseModel):
    ok: bool = True
    message: str


class VerifyRequest(BaseModel):
    token: str = Field(max_length=128)


class SignedIn(BaseModel):
    user_id: int
    email: str
    new_user: bool


class Invite(BaseModel):
    valid: bool
    league: str | None = None


def verify_url(token: str) -> str:
    return f"{settings().public_url.rstrip('/')}/login/verify#token={quote(token)}"


@router.post("/request", response_model=Sent, dependencies=[Depends(throttle)])
async def request_link(body: LinkRequest, request: Request, background: BackgroundTasks) -> Sent:
    same_origin(request)
    try:
        with session_scope() as session:
            link = auth.request_link(
                session, body.email, invite=body.invite, requested_from=client_address(request)
            )
            asked = auth.note_access_request(session, body.email) if link is None else None
    except auth.LinkRefused as exc:
        raise HTTPException(400, str(exc)) from exc
    if link is not None:
        await run_in_threadpool(
            mail.send, mail.login_mail(link.email, verify_url(link.token), link.purpose)
        )
    owner = settings().access_request_mail_to
    if asked is not None and owner:
        # After the answer, so the visitor doesn't wait for a mail that isn't theirs.
        background.add_task(mail.send, mail.access_request_mail(owner, asked))
    return Sent(message="Als dit adres bij TopScout hoort, staat er een inloglink in je mail.")


@router.post("/verify", response_model=SignedIn, dependencies=[Depends(throttle)])
def verify(body: VerifyRequest, request: Request, response: Response) -> SignedIn:
    same_origin(request)
    try:
        with session_scope() as session:
            user, new_user = auth.use_link(session, body.token)
            token = auth.start_session(session, user, user_agent=request.headers.get("user-agent"))
            out = SignedIn(user_id=user.id, email=user.email, new_user=new_user)
    except auth.LinkError as exc:
        raise HTTPException(400, {"code": exc.code, "message": str(exc)}) from exc
    response.set_cookie(
        COOKIE,
        token,
        max_age=settings().session_days * 86400,
        httponly=True,
        secure=settings().cookie_secure,
        samesite="lax",
        path="/",
    )
    return out


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response) -> Response:
    same_origin(request)
    with session_scope() as session:
        auth.end_session(session, request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    response.status_code = 204
    return response


@router.get("/invite/{code}", response_model=Invite, dependencies=[Depends(throttle)])
def invite(code: str) -> Invite:
    with session_scope() as session:
        league = auth.open_league(session, code)
        return Invite(valid=league is not None, league=league.name if league else None)
