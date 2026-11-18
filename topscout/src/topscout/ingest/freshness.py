"""How fresh is the data, and who needs to know (Failure modes: "Agent upload").

Freshness is when a source last *said* something, whether new or the same again
(`raw_payload.last_seen_at`). A source that silently stops being fetched never records
a failure, so staleness is judged on age, not on errors. A stale source opens an owner
alert (kind `stale`); fresh data resolves it. Recommendations show the "as of" time.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from topscout.core import alerts
from topscout.core import models as m
from topscout.core.models import RawPayload
from topscout.ingest.sources import scorito
from topscout.settings import settings

SEEN = func.coalesce(RawPayload.last_seen_at, RawPayload.fetched_at)


@dataclass(frozen=True)
class Watch:
    key: str
    label: str
    where: ColumnElement[bool]
    max_age: timedelta
    severity: str
    # Older than this, the alert turns critical (the news watch: 6 h warning, 24 h).
    critical_after: timedelta | None = None


NEWS_STALE = timedelta(hours=6)
NEWS_CRITICAL = timedelta(hours=24)


def watches(session: Session | None = None) -> list[Watch]:
    s = settings()
    out = [
        Watch(
            "agent",
            "agent uploads (Scorito)",
            RawPayload.fetched_by.like("agent:%"),
            timedelta(seconds=s.agent_stale_after_s),
            "critical",
        ),
        # Per Scorito host too: from 2026-10-13 Cloudflare blocked football.scorito.com
        # while platform.scorito.com still answered, and the deadlines kept "agent"
        # fresh for days. Each host is fetched at least daily by the agent's plan.
        *(
            Watch(
                f"agent:{urlsplit(host).netloc}",
                f"Scorito {what} ({urlsplit(host).netloc})",
                RawPayload.endpoint.like(f"{host}/%"),
                timedelta(seconds=s.agent_stale_after_s),
                "critical",
            )
            for host, what in (
                (scorito.FOOTBALL, "matches, lineups and players"),
                (scorito.MANAGER, "prices and points"),
            )
        ),
        # Deadlines come from Scorito through the agent (Edge cases: "Agent down").
        Watch(
            "scorito.market_structure",
            "Scorito round deadlines",
            RawPayload.source == "scorito.market_structure",
            timedelta(days=2),
            "critical",
        ),
        Watch(
            "blessuresenschorsingen",
            "blessuresenschorsingen.nl",
            RawPayload.source == "blessuresenschorsingen",
            timedelta(hours=12),
            "warning",
        ),
        Watch(
            "fcupdate",
            "fcupdate.nl",
            RawPayload.source == "fcupdate",
            timedelta(hours=12),
            "warning",
        ),
        # The season list every 6 hours; without it no new match's xG arrives.
        Watch(
            "fotmob.league",
            "FotMob expected goals",
            RawPayload.source == "fotmob.league",
            timedelta(days=1),
            "warning",
        ),
    ]
    # The news worker (slice 7, T20): only while the switch is on and a source collects,
    # so a quiet layer never alerts.
    if s.news_enabled and session is not None and _collecting(session):
        out.append(
            Watch(
                "news",
                "news sources",
                RawPayload.source.like("news.%"),
                NEWS_STALE,
                "warning",
                critical_after=NEWS_CRITICAL,
            )
        )
    if s.odds_api_key:
        out.append(
            Watch(
                "odds.events",
                "odds API kickoffs",
                RawPayload.source == "odds.events",
                timedelta(days=2),
                "warning",
            )
        )
    # A paused source isn't fetched, so it is never fresh; its open alert resolves.
    return [w for w in out if w.key not in s.paused]


@dataclass(frozen=True)
class Freshness:
    key: str
    label: str
    last_seen: datetime | None
    age: timedelta | None
    stale: bool


def freshness(session: Session, now: datetime | None = None) -> list[Freshness]:
    at = now or datetime.now(UTC)
    out = []
    for w in watches(session):
        last = session.scalar(select(func.max(SEEN)).where(w.where))
        age = None if last is None else at - last
        out.append(Freshness(w.key, w.label, last, age, age is None or age > w.max_age))
    return out


def check(session: Session, now: datetime | None = None) -> list[Freshness]:
    """Open or resolve `stale` alerts. Run periodically on the alerts worker."""
    at = now or datetime.now(UTC)
    result = freshness(session, at)
    by_key = {w.key: w for w in watches(session)}
    severity = {k: w.severity for k, w in by_key.items()}
    for f in result:
        w = by_key[f.key]
        if w.critical_after is not None and (f.age is None or f.age > w.critical_after):
            severity[f.key] = "critical"
    stale = set()
    for f in result:
        if f.stale:
            stale.add(f.key)
            since = "never" if f.last_seen is None else f"{f.last_seen:%Y-%m-%d %H:%M} UTC"
            alerts.raise_alert(
                session,
                "stale",
                f.key,
                f"No fresh data from {f.label} (last: {since})",
                severity=severity[f.key],
                details={"last_seen": f.last_seen.isoformat() if f.last_seen else None},
                now=at,
            )
    alerts.resolve(session, "stale", keep=stale or {"<none>"}, now=at)
    return result


def as_of(session: Session) -> datetime | None:
    """The Scorito data's "as of" time, for the badge on recommendations."""
    return session.scalar(select(func.max(SEEN)).where(RawPayload.source.like("scorito.%")))


# --- the news layer's status (slice 7, R25): one place for the feed and the admin strip -------


def _collecting(session: Session) -> bool:
    return bool(
        session.scalar(
            select(func.count())
            .select_from(m.NewsSource)
            .where(m.NewsSource.enabled.is_(True), m.NewsSource.trust != "dropped")
        )
    )


@dataclass(frozen=True)
class NewsSourceStatus:
    source_id: int
    name: str
    last_discovery_at: datetime | None
    failing_since: datetime | None


@dataclass(frozen=True)
class NewsStatus:
    # "Bronnen bekeken om": the oldest last successful discovery among collecting sources.
    checked_at: datetime | None
    # The gap-2 watch: the newest news payload of any source.
    last_payload_at: datetime | None
    # Why extraction can't run (waiting_key, waiting_eval, waiting_budget), or None.
    blocked: str | None
    # "Niet alle bronnen bijgewerkt sinds …": a source not discovered for 6 hours (or
    # never, or failing that long), or extraction blocked (R25).
    stale: bool
    sources: list[NewsSourceStatus] = field(default_factory=list)


def news_status(session: Session, now: datetime | None = None) -> NewsStatus:
    from topscout.ingest import news

    at = now or datetime.now(UTC)
    rows = session.scalars(
        select(m.NewsSource)
        .where(m.NewsSource.enabled.is_(True), m.NewsSource.trust != "dropped")
        .order_by(m.NewsSource.name)
    ).all()
    sources = [
        NewsSourceStatus(s.id, s.name, s.last_discovery_at, s.discovery_failing_since) for s in rows
    ]
    seen = [s.last_discovery_at for s in sources if s.last_discovery_at is not None]
    checked = min(seen) if seen else None
    blocked = news.blocked(session, at, alert=False) if sources else None
    stale = bool(sources) and (
        blocked is not None
        or len(seen) < len(sources)
        or (checked is not None and at - checked > NEWS_STALE)
        or any(s.failing_since is not None and at - s.failing_since >= NEWS_STALE for s in sources)
    )
    last = session.scalar(select(func.max(SEEN)).where(RawPayload.source.like("news.%")))
    return NewsStatus(checked, last, blocked, stale, sources)
