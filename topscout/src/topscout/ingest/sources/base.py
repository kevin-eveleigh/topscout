"""The fetch side of an adapter: describe a request, fetch it, hand back raw bytes.

Pure HTTP and JSON, no database: the residential agent imports this package, and an
import-linter contract keeps `topscout.core` and SQLAlchemy out of it (design D2, D4).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from topscout.ingest.sources import fingerprint

USER_AGENT = "TopScout/0.1 (+https://topscout.keyup.nl; private fantasy tool)"
TIMEOUT = httpx.Timeout(20.0, connect=5.0)


class FetchError(RuntimeError):
    """The source did not return a payload worth storing (HTTP error, error envelope)."""


class Blocked(FetchError):
    """A bot challenge (Scorito's Cloudflare) instead of data: this IP can't fetch here."""


class NotFound(FetchError):
    """The endpoint answered 404: nothing to store, and no reason to ask again soon."""


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


@dataclass(frozen=True)
class Request:
    """One fetch. `params` are stored with the payload and hashed: path ids, the query,
    and context such as the market round a batch of matches belongs to."""

    adapter: str
    url: str
    params: dict[str, Any] = field(default_factory=dict)
    # What gets stored as the endpoint, when `url` carries a secret (the odds API key).
    public_url: str | None = None
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def endpoint(self) -> str:
        return self.public_url or self.url

    @property
    def host(self) -> str:
        return urlsplit(self.endpoint).netloc

    @property
    def params_hash(self) -> str:
        return sha256(canonical(self.params))

    @property
    def key(self) -> str:
        """Identifies the request across runs (agent state, TTL bookkeeping)."""
        return f"{self.adapter} {self.endpoint} {self.params_hash[:12]}"


@dataclass(frozen=True)
class Fetched:
    """A fetched payload, exactly as the source sent it."""

    adapter: str
    endpoint: str
    params: dict[str, Any]
    body: bytes
    content_type: str
    fetched_at: datetime

    @property
    def content_hash(self) -> str:
        """Over the body, or over the part a noisy source's information is in
        (`fingerprint`): a load that differs only in noise is a duplicate."""
        return fingerprint.content_hash(self.adapter, self.body)

    @property
    def params_hash(self) -> str:
        return sha256(canonical(self.params))

    def json(self) -> Any:
        return json.loads(self.body)


def now() -> datetime:
    return datetime.now(UTC)


def client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}, follow_redirects=True)


def fetch(request: Request, http: httpx.Client, *, expect_json: bool = True) -> Fetched:
    """GET one request. Raises `Blocked` on a bot challenge, `FetchError` on anything
    that isn't a successful payload: those are never stored."""
    headers = {"Accept": "application/json"} if expect_json else {}
    try:
        res = http.get(request.url, headers={**headers, **request.headers})
    except httpx.HTTPError as exc:
        raise FetchError(f"{request.adapter}: {type(exc).__name__}") from exc
    content_type = (
        res.headers.get("content-type", "").split(";")[0].strip() or "application/octet-stream"
    )
    if res.status_code in (403, 429, 503) and "text/html" in content_type:
        raise Blocked(f"{request.adapter}: HTTP {res.status_code} challenge from {request.host}")
    if res.status_code == 404:
        raise NotFound(f"{request.adapter}: HTTP 404")
    if res.status_code >= 400:
        raise FetchError(f"{request.adapter}: HTTP {res.status_code}")
    if expect_json:
        if "json" not in content_type:
            raise Blocked(f"{request.adapter}: {content_type} instead of JSON from {request.host}")
        body = res.json()
        if isinstance(body, dict) and body.get("ResultCode", 0) not in (0, None):
            raise FetchError(f"{request.adapter}: ResultCode {body.get('ResultCode')}")
    return Fetched(
        adapter=request.adapter,
        endpoint=request.endpoint,
        params=request.params,
        body=res.content,
        content_type=content_type,
        fetched_at=now(),
    )
