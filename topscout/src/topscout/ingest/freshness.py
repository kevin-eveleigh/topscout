"""How fresh is the data, and who needs to know (Failure modes: "Agent upload").

Freshness is when a source last *said* something, whether new or the same again
(`raw_payload.last_seen_at`). A source that silently stops being fetched never records
a failure, so staleness is judged on age, not on errors. A stale source opens an owner
alert (kind `stale`); fresh data resolves it. Recommendations show the "as of" time.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from topscout.core import alerts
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


def watches() -> list[Watch]:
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
    return out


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
    for w in watches():
        last = session.scalar(select(func.max(SEEN)).where(w.where))
        age = None if last is None else at - last
        out.append(Freshness(w.key, w.label, last, age, age is None or age > w.max_age))
    return out


def check(session: Session, now: datetime | None = None) -> list[Freshness]:
    """Open or resolve `stale` alerts. Run periodically on the alerts worker."""
    at = now or datetime.now(UTC)
    result = freshness(session, at)
    severity = {w.key: w.severity for w in watches()}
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
