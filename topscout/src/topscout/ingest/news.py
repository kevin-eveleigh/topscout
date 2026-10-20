"""The news layer's pipeline (slice 7, docs/designs/news-layer.md).

Sources the owner curates are discovered on a schedule (RSS, sitemap or a listing
page), their articles fetched through the URL guard (`ingest.sources.news`) at
discovery and once more six hours later, stored raw and parsed deterministically
(`ingest.parsers.news`). Reading an article into claims is a separate step with its own
cache, so a reparse never calls the LLM (R2); the claim rules live in `news_claims`.

Everything here is off while `TOPSCOUT_NEWS_ENABLED` is (R6).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from urllib.parse import urlsplit

import httpx
from sqlalchemy.orm import Session

from topscout.core import alerts
from topscout.core import models as m
from topscout.ingest.sources import news as fetch
from topscout.settings import settings

log = logging.getLogger(__name__)

# A robots.txt that answered nothing (5xx, down) is asked again after this, not 24 h.
ROBOTS_RETRY = timedelta(hours=1)


def enabled() -> bool:
    return settings().news_enabled


def hosts_of(source: m.NewsSource) -> frozenset[str]:
    return fetch.allowed_hosts(source.base_url, source.hosts or [])


def bump(source: m.NewsSource, now: datetime) -> None:
    """Every edit, pause, resume and trust change: queued jobs for the old revision are
    no longer applied (R28)."""
    source.revision += 1
    source.updated_at = now


# --- robots.txt, cached 24 hours per host --------------------------------------------------------


def robots(
    session: Session,
    url: str,
    hosts: frozenset[str],
    http: httpx.Client,
    now: datetime,
    *,
    resolver: fetch.Resolver = fetch.resolve,
) -> str:
    """May we fetch `url`? `allow`, `disallow` or `unavailable` (don't fetch now)."""
    host = (urlsplit(url).hostname or "").lower()
    row = session.get(m.NewsRobots, host)
    fresh = row is not None and now - row.fetched_at < (
        fetch.ROBOTS_TTL if row.status is not None and row.status < 500 else ROBOTS_RETRY
    )
    if not fresh:
        status, body, error = fetch.fetch_robots(host, hosts, http, resolver=resolver)
        if row is None:
            row = m.NewsRobots(host=host, fetched_at=now)
            session.add(row)
        if status is None or status >= 500:
            # No answer: keep a body we had (RFC 9309 allows a cached copy), ask again soon.
            row.error = error
            if row.status is None or row.status >= 500 or now - row.fetched_at > timedelta(days=7):
                row.status, row.body, row.fetched_at = status, None, now
        else:
            row.status, row.body, row.error, row.fetched_at = status, body, None, now
        session.flush()
    return fetch.robots_verdict(row.status, row.body, url)


def pause_for_robots(session: Session, source: m.NewsSource, url: str, now: datetime) -> None:
    """A disallow pauses the source (no verdict on its quality) and tells the owner."""
    if source.enabled or source.paused_reason != "robots":
        source.enabled, source.paused_reason, source.paused_at = False, "robots", now
        source.resume_requested_at = None
        bump(source, now)
    alerts.raise_alert(
        session,
        "news_robots",
        f"source:{source.id}",
        f"{source.name}: robots.txt disallows {url[:200]}; collection is paused",
        severity="info",
        details={"source_id": source.id, "url": url},
        now=now,
    )
