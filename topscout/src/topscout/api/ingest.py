"""`POST /ingest`: the residential agent uploads raw payloads here (D7, D17).

- Auth: an ingest-only bearer token (hashed at rest, revocable, limited to adapter
  prefixes such as `scorito.`). Endpoints must be on the adapter's own hosts.
- Idempotent on content: the same payload again is a `duplicate` that only moves
  `last_seen_at`. A new payload is stored and its parse is queued in the same commit.
- Rate-limited per token, and more tightly per client address on bad credentials.
- Bodies may be gzip-compressed (`Content-Encoding: gzip`), capped after decompression.

`POST /ingest/blocked`: the agent reports that a host answered with a bot challenge or a
block page. That opens a critical owner alert (`agent_blocked`, one per host), and the
next payload uploaded from that host resolves it. Without it a block went unnoticed for
days (2026-10-13 on: Cloudflare blocked football.scorito.com, while the round deadlines
from platform.scorito.com kept every staleness check and the dead-man switch green).
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import threading
import time
import zlib
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from topscout.api.ratelimit import Buckets
from topscout.core import alerts, jobs, tokens
from topscout.core.db import session_scope
from topscout.ingest import service
from topscout.ingest.sources import HOSTS
from topscout.ingest.sources.base import Fetched
from topscout.ingest.sources.fingerprint import content_hash
from topscout.settings import settings

log = logging.getLogger(__name__)
router = APIRouter()

PARSE_TASK = "parse_payload"
PARSE_LOCK = "ingest-parse"  # one parse at a time, in upload order
FUTURE_SLACK = timedelta(minutes=5)
BLOCKED = "agent_blocked"


class Upload(BaseModel):
    adapter: str = Field(max_length=64)
    endpoint: str = Field(max_length=2000)
    params: dict[str, Any] = Field(default_factory=dict)
    fetched_at: datetime
    content_type: str = Field(default="application/json", max_length=64)
    content_hash: str | None = Field(default=None, max_length=64)
    body_b64: str


class BlockedReport(BaseModel):
    adapter: str = Field(max_length=64)
    host: str = Field(max_length=255)
    error: str = Field(max_length=500)
    until: datetime


def _limits() -> tuple[Buckets, Buckets]:
    s = settings()
    return Buckets(s.ingest_burst, s.ingest_per_second), Buckets(
        s.auth_fail_burst, s.auth_fail_per_second
    )


per_token, per_address = _limits()


def reset_limits() -> None:
    """Tests (and settings changes) start from full buckets."""
    global per_token, per_address
    per_token, per_address = _limits()


def _too_many(wait: float) -> HTTPException:
    return HTTPException(429, "rate limited", headers={"Retry-After": str(max(1, round(wait)))})


def _bearer(authorization: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def _gunzip(data: bytes, limit: int) -> bytes:
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        out = inflater.decompress(data, limit + 1)
    except zlib.error as exc:
        raise HTTPException(400, "bad gzip body") from exc
    if len(out) > limit or inflater.unconsumed_tail:
        raise HTTPException(413, "payload too large")
    return out


_last_agent_ping = 0.0
_ping_lock = threading.Lock()


def _ping_agent_check() -> None:
    """At most every 10 minutes; a failed ping is logged, never raised."""
    global _last_agent_ping
    url = settings().healthchecks_agent_ping_url
    with _ping_lock:
        if not url or time.monotonic() - _last_agent_ping < 600:
            return
        _last_agent_ping = time.monotonic()
    try:
        httpx.get(url, timeout=10).raise_for_status()
    except httpx.HTTPError as exc:
        log.warning("agent check ping failed: %s", exc)


def _authenticate(request: Request, authorization: str | None):
    """Returns (session-independent) token name and sources, or raises 401/429."""
    address = request.client.host if request.client else "unknown"
    with session_scope() as session:
        token = tokens.verify(session, _bearer(authorization))
        if token is not None:
            return token.id, token.name, list(token.sources)
    wait = per_address.take(address)
    if wait:
        raise _too_many(wait)
    raise HTTPException(
        401, "invalid or revoked ingest token", headers={"WWW-Authenticate": "Bearer"}
    )


def _store(fetched: Fetched, fetched_by: str) -> tuple[service.Stored, str]:
    with session_scope() as session:
        stored = service.store(session, fetched, fetched_by)
        # Data from a host is the proof a block on it has lifted.
        alerts.resolve(session, BLOCKED, urlsplit(fetched.endpoint).netloc)
        args = {"raw_payload_id": stored.raw_payload_id}
        if not stored.needs_parse:
            parse = "not needed"
        elif jobs.queued(session, PARSE_TASK, args):
            parse = "already queued"
        else:
            jobs.defer(session, "default", PARSE_TASK, args, lock=PARSE_LOCK)
            parse = "queued"
    return stored, parse


@router.get("/ingest/whoami")
def whoami(request: Request, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _, name, sources = _authenticate(request, authorization)
    return {"token": name, "sources": sources}


@router.post("/ingest", status_code=201)
async def ingest(
    request: Request,
    response: Response,
    background: BackgroundTasks,
    authorization: str | None = Header(default=None),
    content_encoding: str | None = Header(default=None),
) -> dict[str, Any]:
    token_id, name, sources = await run_in_threadpool(_authenticate, request, authorization)
    wait = per_token.take(f"token:{token_id}")
    if wait:
        raise _too_many(wait)

    limit = settings().ingest_max_bytes
    raw = await request.body()
    if len(raw) > 2 * limit:
        raise HTTPException(413, "payload too large")
    if (content_encoding or "").lower() == "gzip":
        raw = _gunzip(raw, 2 * limit)
    try:
        upload = Upload.model_validate(json.loads(raw))
        body = base64.b64decode(upload.body_b64, validate=True)
    except (ValueError, ValidationError, binascii.Error) as exc:
        raise HTTPException(422, f"bad upload: {str(exc)[:300]}") from exc
    if len(body) > limit:
        raise HTTPException(413, "payload too large")

    if not tokens.allows(sources, upload.adapter):
        raise HTTPException(403, f"token {name!r} may not upload {upload.adapter!r}")
    hosts = HOSTS.get(upload.adapter)
    if hosts is None:
        raise HTTPException(422, f"unknown adapter {upload.adapter!r}")
    parts = urlsplit(upload.endpoint)
    if parts.scheme != "https" or parts.netloc not in hosts:
        raise HTTPException(422, f"endpoint host not allowed for {upload.adapter}")
    if upload.content_hash and upload.content_hash != content_hash(upload.adapter, body):
        raise HTTPException(422, "content_hash does not match the body")
    fetched_at = upload.fetched_at
    if fetched_at.tzinfo is None:
        raise HTTPException(422, "fetched_at needs a timezone")
    if fetched_at > datetime.now(UTC) + FUTURE_SLACK:
        raise HTTPException(422, "fetched_at is in the future")

    fetched = Fetched(
        adapter=upload.adapter,
        endpoint=upload.endpoint,
        params=upload.params,
        body=body,
        content_type=upload.content_type,
        fetched_at=fetched_at.astimezone(UTC),
    )
    stored, parse = await run_in_threadpool(_store, fetched, f"agent:{name}")
    background.add_task(_ping_agent_check)
    if not stored.created:
        response.status_code = 200
    return {
        "status": "stored" if stored.created else "duplicate",
        "raw_payload_id": stored.raw_payload_id,
        "parse": parse,
    }


def _blocked(report: BlockedReport, token: str) -> None:
    with session_scope() as session:
        alerts.raise_alert(
            session,
            BLOCKED,
            report.host,
            f"Scorito blocks the {token} agent on {report.host}: nothing from it arrives. "
            "The agent tries again every 6 hours; this resolves with the next payload.",
            severity="critical",
            details={
                "adapter": report.adapter,
                "error": report.error,
                "until": report.until.isoformat(),
            },
        )


@router.post("/ingest/blocked")
async def blocked(
    request: Request, report: BlockedReport, authorization: str | None = Header(default=None)
) -> dict[str, Any]:
    token_id, name, sources = await run_in_threadpool(_authenticate, request, authorization)
    wait = per_token.take(f"token:{token_id}")
    if wait:
        raise _too_many(wait)
    if not tokens.allows(sources, report.adapter):
        raise HTTPException(403, f"token {name!r} may not report {report.adapter!r}")
    if report.host not in HOSTS.get(report.adapter, frozenset()):
        raise HTTPException(422, f"host not allowed for {report.adapter}")
    if report.until.tzinfo is None:
        raise HTTPException(422, "until needs a timezone")
    await run_in_threadpool(_blocked, report, name)
    return {"status": "alerted"}
