"""Worker tasks. Slice 2: the dead-man-switch heartbeat (D5)."""

from __future__ import annotations

import logging

import httpx

from topscout.settings import settings
from topscout.worker.app import app

log = logging.getLogger(__name__)


def ping(url: str, client: httpx.Client | None = None) -> bool:
    """One ping to healthchecks.io. Failure is logged, never raised: the missing ping IS
    the alarm, and a retry storm would only delay the next scheduled one."""
    try:
        (client or httpx).get(url, timeout=10).raise_for_status()
        return True
    except httpx.HTTPError as exc:
        log.warning("heartbeat ping failed: %s", exc)
        return False


@app.periodic(cron=settings().heartbeat_cron, periodic_id="heartbeat")
@app.task(queue="alerts", name="heartbeat")
def heartbeat(timestamp: int) -> None:
    url = settings().healthchecks_ping_url
    if url:
        ping(url)
    else:
        log.info("heartbeat at %s (no ping URL configured)", timestamp)
