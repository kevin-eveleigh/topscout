"""Uploading raw payloads to the server's `/ingest`, with retry and a local spool.

A payload is fetched from Scorito once. If the server can't take it right now (down,
deploying, rate-limiting), it waits in the spool and goes up first on the next run, so
a server outage never costs a second Scorito request.
"""

from __future__ import annotations

import base64
import gzip
import json
import logging
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from topscout.ingest.sources.base import USER_AGENT, Fetched

log = logging.getLogger(__name__)
RETRIES = 3


class AuthError(RuntimeError):
    """401/403: the token is wrong, revoked or not allowed this source. Stop the run."""


class Rejected(RuntimeError):
    """The server refused this payload for good (422/413): retrying won't help."""


class Unavailable(RuntimeError):
    """The server can't take it now: spool and retry next run."""


def document(fetched: Fetched) -> dict[str, Any]:
    return {
        "adapter": fetched.adapter,
        "endpoint": fetched.endpoint,
        "params": fetched.params,
        "fetched_at": fetched.fetched_at.isoformat(),
        "content_type": fetched.content_type,
        "content_hash": fetched.content_hash,
        "body_b64": base64.b64encode(fetched.body).decode(),
    }


class Uploader:
    def __init__(
        self,
        server: str,
        token: str,
        spool: Path,
        http: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.url = server.rstrip("/") + "/ingest"
        self.token = token
        self.spool_dir = spool
        self.http = http or httpx.Client(timeout=httpx.Timeout(60.0, connect=10.0))
        self.sleep = sleep

    def send(self, doc: dict[str, Any]) -> dict[str, Any]:
        data = gzip.compress(json.dumps(doc).encode())
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
            "User-Agent": USER_AGENT,
        }
        wait = 2.0
        for attempt in range(1, RETRIES + 1):
            try:
                res = self.http.post(self.url, content=data, headers=headers)
            except httpx.HTTPError as exc:
                problem = f"{type(exc).__name__}"
            else:
                if res.status_code in (200, 201):
                    return res.json()
                if res.status_code in (401, 403):
                    raise AuthError(f"{res.status_code}: {res.text[:200]}")
                if res.status_code in (400, 413, 422):
                    raise Rejected(f"{res.status_code}: {res.text[:300]}")
                problem = f"HTTP {res.status_code}"
                if res.status_code == 429:
                    wait = min(60.0, float(res.headers.get("Retry-After") or wait))
            if attempt < RETRIES:
                log.info(
                    "upload attempt %d failed (%s); retrying in %.0f s", attempt, problem, wait
                )
                self.sleep(wait)
                wait *= 4
        raise Unavailable(problem)

    def report_blocked(self, adapter: str, host: str, error: str, until: datetime) -> bool:
        """Tell the server a host blocked us, so the owner hears of it now (it opens an
        owner alert). Best effort: a failed report is logged and the run goes on."""
        try:
            res = self.http.post(
                self.url + "/blocked",
                json={"adapter": adapter, "host": host, "error": error[:500],
                      "until": until.isoformat()},
                headers={"Authorization": f"Bearer {self.token}", "User-Agent": USER_AGENT},
            )  # fmt: skip
        except httpx.HTTPError as exc:
            log.warning("couldn't report the block (%s)", type(exc).__name__)
            return False
        if res.status_code != 200:
            log.warning("couldn't report the block (HTTP %d)", res.status_code)
            return False
        return True

    def upload(self, fetched: Fetched) -> str:
        """Send one payload; on a transient failure, keep it in the spool."""
        doc = document(fetched)
        try:
            return self.send(doc)["status"]
        except Unavailable as exc:
            self.spool(doc)
            log.warning("server unavailable (%s): spooled %s", exc, fetched.adapter)
            return "spooled"

    def spool(self, doc: dict[str, Any]) -> Path:
        self.spool_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        name = f"{doc['fetched_at'].replace(':', '')}-{doc['content_hash'][:16]}.json.gz"
        path = self.spool_dir / name
        path.write_bytes(gzip.compress(json.dumps(doc).encode()))
        path.chmod(0o600)
        return path

    def flush_spool(self) -> tuple[int, int]:
        """Upload spooled payloads, oldest first. Returns (sent, left)."""
        files = sorted(self.spool_dir.glob("*.json.gz")) if self.spool_dir.exists() else []
        sent = 0
        for path in files:
            doc = json.loads(gzip.decompress(path.read_bytes()))
            try:
                self.send(doc)
            except Unavailable:
                break
            except Rejected as exc:
                log.error("server rejected spooled %s for good: %s", path.name, exc)
            path.unlink()
            sent += 1
        return sent, len(files) - sent
