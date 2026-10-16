"""One agent run: flush the spool, then fetch whatever is due (re-planning after each
fetch, so a round's match list learned this run is used this run), upload each payload,
and stop at the request cap. launchd starts a run every 30 minutes.

On a Cloudflare challenge or block page the agent leaves that host alone for 6 hours
instead of retrying: this is the only IP that fetches Scorito (D17). The other hosts go
on (2026-10-13: football.scorito.com blocked us, and one global backoff also stopped the
prices and points from footballmanager-query.scorito.com for days). It reports the block
to the server (`/ingest/blocked`), which alerts the owner.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from topscout.agent import keychain
from topscout.agent.schedule import plan
from topscout.agent.state import State, default_dir
from topscout.agent.upload import AuthError, Rejected, Uploader
from topscout.ingest.sources import base, scorito

log = logging.getLogger(__name__)
BACKOFF_WHEN_BLOCKED = timedelta(hours=6)


@dataclass
class Config:
    server: str = "https://topscout.keyup.nl"
    state_dir: Path | None = None
    season: scorito.Season = field(default_factory=scorito.Season)
    max_requests: int = 40
    delay: tuple[float, float] = (2.0, 4.0)  # seconds between Scorito requests

    @property
    def account(self) -> str:
        """The keychain account, and the state folder: one per server."""
        return urlsplit(self.server).netloc

    @property
    def dir(self) -> Path:
        return self.state_dir or default_dir() / self.account

    def state(self) -> State:
        return State.load(self.dir / "state.json")


@dataclass
class Summary:
    fetched: int = 0
    # Every Scorito request counts toward the cap and waits its turn, a 404 or a failed one
    # too (until 2026-10-16 they did neither, and no log line said they happened).
    asked: int = 0
    not_found: int = 0
    failed: int = 0
    uploaded: dict[str, int] = field(default_factory=dict)
    spool_sent: int = 0
    spool_left: int = 0
    stopped: str | None = None

    def count(self, status: str) -> None:
        self.uploaded[status] = self.uploaded.get(status, 0) + 1


def run_once(
    config: Config,
    *,
    token: str | None = None,
    scorito_http: httpx.Client | None = None,
    uploader: Uploader | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
    planner: Callable = plan,
) -> Summary:
    summary = Summary()
    state = config.state()
    now = clock()
    for host, until in state.blocked_hosts(now).items():
        log.warning("backing off %s until %s UTC", host, f"{until:%Y-%m-%d %H:%M}")
    token = token or keychain.get(config.account)
    if not token:
        raise SystemExit(f"no ingest token for {config.account}: run `topscout agent set-token`")
    uploader = uploader or Uploader(config.server, token, config.dir / "spool", sleep=sleep)
    http = scorito_http or base.client()

    try:
        summary.spool_sent, summary.spool_left = uploader.flush_spool()
        if summary.spool_left:
            summary.stopped = "server unavailable: spool not empty"
            return summary
        attempted: set[str] = set()
        while summary.asked < config.max_requests:
            blocked = state.blocked_hosts(clock())
            due = [
                d
                for d in planner(state, config.season, clock())
                if d.request.key not in attempted and d.request.host not in blocked
            ]
            if not due:
                if blocked and not summary.asked and summary.stopped is None:
                    summary.stopped = "backing off " + ", ".join(
                        f"{h} until {u:%Y-%m-%d %H:%M} UTC" for h, u in sorted(blocked.items())
                    )
                break
            job = due[0]
            attempted.add(job.request.key)
            if summary.asked:
                sleep(random.uniform(*config.delay))
            summary.asked += 1
            try:
                fetched = base.fetch(job.request, http)
            except base.Blocked as exc:
                until = clock() + BACKOFF_WHEN_BLOCKED
                state.blocked[job.request.host] = until
                state.last_error = str(exc)
                summary.stopped = f"blocked: {exc}"
                log.error("Scorito blocked this IP (%s); leaving %s alone for 6 h", exc,
                          job.request.host)  # fmt: skip
                uploader.report_blocked(job.request.adapter, job.request.host, str(exc), until)
                continue
            except base.NotFound:
                state.fetched[job.request.key] = clock().isoformat()  # ask again after the TTL
                summary.not_found += 1
                log.info("%s %s (%s): 404, asking again after its TTL", job.request.adapter,
                         job.request.params.get("market_round_id", ""), job.why)  # fmt: skip
                continue
            except base.FetchError as exc:
                state.last_error = str(exc)
                summary.failed += 1
                log.warning("fetch failed (%s): %s", job.why, exc)
                continue
            summary.fetched += 1
            state.fetched[job.request.key] = fetched.fetched_at.isoformat()
            try:
                state.learn(fetched)
            except (ValueError, KeyError) as exc:
                log.warning("couldn't read %s for planning: %s", fetched.adapter, exc)
            try:
                status = uploader.upload(fetched)
            except Rejected as exc:
                log.error("server rejected %s: %s", fetched.adapter, exc)
                status = "rejected"
            summary.count(status)
            if status in ("stored", "duplicate"):
                state.last_upload = clock()
            log.info("%s %s (%s): %s", fetched.adapter, fetched.params.get("market_round_id", ""),
                     job.why, status)  # fmt: skip
    except AuthError as exc:
        state.last_error = f"auth: {exc}"
        summary.stopped = f"the server refused the token: {exc}"
        log.error(summary.stopped)
    finally:
        state.last_run = clock()
        state.save()
        if scorito_http is None:
            http.close()
    return summary
