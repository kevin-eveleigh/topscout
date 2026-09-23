"""Worker tasks.

- `heartbeat` (alerts): the dead-man switch (D5).
- `parse_payload` (default): parse what `/ingest` stored, one at a time, in upload order.
- Server-side sources (default): blessuresenschorsingen.nl, fcupdate.nl and the odds
  API, fetched from this box on a schedule (design: Constraints).
- `check_freshness` and `notify_owner` (alerts): stale data and other owner alerts go
  to healthchecks.io until Telegram arrives in slice 5.
"""

from __future__ import annotations

import json
import logging

import httpx

from topscout.core import alerts
from topscout.core.db import session_scope
from topscout.core.models import RawPayload
from topscout.ingest import freshness, parity, service
from topscout.ingest.sources import base, scorito, web
from topscout.settings import settings
from topscout.worker.app import app

log = logging.getLogger(__name__)

# Parsing these can change what the ruleset parity check sees.
PARITY_INPUTS = {scorito.MARKET_STRUCTURE, scorito.GAME_PHASES, scorito.ROUND_ENRICHED}


def ping(url: str, client: httpx.Client | None = None, *, body: str | None = None) -> bool:
    """One ping to healthchecks.io. Failure is logged, never raised: the missing ping IS
    the alarm, and a retry storm would only delay the next scheduled one."""
    try:
        http = client or httpx
        res = http.post(url, content=body, timeout=10) if body else http.get(url, timeout=10)
        res.raise_for_status()
        return True
    except httpx.HTTPError as exc:
        log.warning("healthchecks ping failed: %s", exc)
        return False


@app.periodic(cron=settings().heartbeat_cron, periodic_id="heartbeat")
@app.task(queue="alerts", name="heartbeat")
def heartbeat(timestamp: int) -> None:
    url = settings().healthchecks_ping_url
    if url:
        ping(url)
    else:
        log.info("heartbeat at %s (no ping URL configured)", timestamp)


@app.task(queue="default", name="parse_payload")
def parse_payload(raw_payload_id: int) -> None:
    with session_scope() as session:
        report = service.parse(session, raw_payload_id)
        source = session.get(RawPayload, raw_payload_id).source
        if report is not None and source in PARITY_INPUTS:
            parity.run(session)
    log.info("parsed #%s %s: %s", raw_payload_id, source, report and report.as_dict())


def fetch_and_parse(request: base.Request, *, expect_json: bool = True) -> dict:
    """Fetch one server-reachable source, store it raw, parse it. A fetch failure is
    logged; the freshness check turns a lasting one into an owner alert."""
    with base.client() as http:
        fetched = base.fetch(request, http, expect_json=expect_json)
    with session_scope() as session:
        stored = service.store(session, fetched, "worker")
        report = service.parse(session, stored.raw_payload_id) if stored.needs_parse else None
    return {
        "adapter": request.adapter,
        "raw_payload_id": stored.raw_payload_id,
        "created": stored.created,
        "report": report and report.as_dict(),
    }


def _source(request: base.Request, expect_json: bool) -> None:
    if not settings().fetch_sources:
        log.info("server-side fetching is off: skipping %s", request.adapter)
        return
    try:
        log.info("fetched %s", fetch_and_parse(request, expect_json=expect_json))
    except base.FetchError as exc:
        log.warning("fetch failed: %s", exc)


@app.periodic(cron="7,37 * * * *", periodic_id="fetch_blessures")
@app.task(queue="default", name="fetch_blessures")
def fetch_blessures(timestamp: int) -> None:
    _source(web.blessures(), expect_json=False)


@app.periodic(cron="22 * * * *", periodic_id="fetch_fcupdate")
@app.task(queue="default", name="fetch_fcupdate")
def fetch_fcupdate(timestamp: int) -> None:
    _source(web.fcupdate(), expect_json=False)


@app.periodic(cron="15 */6 * * *", periodic_id="fetch_odds_events")
@app.task(queue="default", name="fetch_odds_events")
def fetch_odds_events(timestamp: int) -> None:
    """Free of quota: kickoff times for the next round, the T8 cross-check."""
    key = settings().odds_api_key
    if key:
        _source(web.odds_events(key), expect_json=True)


@app.periodic(cron="45 9,17 * * *", periodic_id="fetch_odds_quotes")
@app.task(queue="default", name="fetch_odds_quotes")
def fetch_odds_quotes(timestamp: int) -> None:
    """Costs quota (2 credits per call); off unless TOPSCOUT_ODDS_QUOTES_ENABLED."""
    s = settings()
    if not (s.fetch_sources and s.odds_api_key and s.odds_quotes_enabled):
        return
    try:
        stored = fetch_and_parse(web.odds_events(s.odds_api_key))  # stored raw too (D4)
    except base.FetchError as exc:
        log.warning("fetch failed: %s", exc)
        return
    with session_scope() as session:
        events = json.loads(session.get(RawPayload, stored["raw_payload_id"]).body)
    ids = [e["id"] for e in events]
    if ids:
        _source(web.odds_quotes(s.odds_api_key, ids), expect_json=True)


@app.periodic(cron="*/30 * * * *", periodic_id="check_freshness")
@app.task(queue="alerts", name="check_freshness")
def check_freshness(timestamp: int) -> None:
    with session_scope() as session:
        freshness.check(session)


@app.periodic(cron="*/15 * * * *", periodic_id="notify_owner")
@app.task(queue="alerts", name="notify_owner")
def notify_owner(timestamp: int) -> None:
    """Success while no owner alert is open; /fail with the list when one is. healthchecks
    emails the owner when the check goes down (until Telegram, slice 5)."""
    url = settings().healthchecks_alerts_ping_url
    with session_scope() as session:
        # Acknowledged alerts stay open (and on the admin page) but don't fail the check.
        open_ = alerts.open_alerts(session, unacknowledged=True)
        summary = "\n".join(f"[{a.severity}] {a.kind}: {a.summary}" for a in open_)
        if url:
            ping(f"{url}/fail", body=summary) if open_ else ping(url)
        for a in open_:
            if a.notified_at is None:
                a.notified_at = a.last_seen_at
    if open_:
        log.warning("%d open owner alert(s):\n%s", len(open_), summary)
