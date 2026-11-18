"""The odds API: bookmaker prices, and kickoff times as a server-side deadline check.

`odds.events` writes no rows. It cross-checks Scorito's data from a source the server can
reach (T8 groundwork): a Scorito round deadline falls at its first kickoff, so a kickoff
the odds API puts earlier than the round's deadline, or a fixture whose kickoff differs,
raises an owner alert.

`odds.quotes` writes `odds_quote` rows stamped with the fetch time, which is what keeps
backtests cutoff-safe (docs/leakage-audit.md).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

from topscout.core import alerts
from topscout.core import models as m
from topscout.ingest import resolve
from topscout.ingest.parsers.availability import _current_season
from topscout.ingest.parsers.base import Context, ParseError, Parser, Report
from topscout.ingest.sources import web
from topscout.ingest.sources.scorito import utc

KICKOFF_TOLERANCE = timedelta(minutes=10)


def _events(body: bytes) -> list[dict[str, Any]]:
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise ParseError(f"not JSON: {exc}") from exc
    if not isinstance(data, list):
        raise ParseError("expected a list of events")
    for e in data:
        for key in ("id", "commence_time", "home_team", "away_team"):
            if key not in e:
                raise ParseError(f"event without {key}")
    return data


class Fixtures:
    """The season's fixtures by the odds API's club names, nearest the event's kickoff."""

    def __init__(self, session: Session, season_id: int):
        self.session, self.season_id = session, season_id
        self.clubs = resolve.Clubs(session, "odds")

    def find(self, home: str, away: str, at: datetime) -> m.Fixture | None:
        h, a = self.clubs.id(home), self.clubs.id(away)
        return resolve.fixture(self.session, h, a, at=at, season_id=self.season_id)


class OddsEvents(Parser):
    adapter = web.ODDS_EVENTS
    version = 1
    provenance = "odds_api"

    def parse(self, body: bytes, params: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            {"home": e["home_team"], "away": e["away_team"], "kickoff": utc(e["commence_time"])}
            for e in _events(body)
        ]

    def apply(self, session: Session, parsed, ctx: Context) -> Report:
        report = Report()
        season = _current_season(session, ctx.observed_at)
        fixtures = Fixtures(session, season.id)
        first_kickoff: dict[int, datetime] = {}
        mismatched = set()
        for e in parsed:
            f = fixtures.find(e["home"], e["away"], e["kickoff"])
            if f is None:
                report.pending["fixture"] += 1
                continue
            report.counts["matched"] += 1
            if abs(f.kickoff_at - e["kickoff"]) > KICKOFF_TOLERANCE:
                key = f"fixture:{f.id}"
                mismatched.add(key)
                alerts.raise_alert(
                    session, "kickoff_mismatch", key,
                    f"{e['home']} - {e['away']}: Scorito kickoff "
                    f"{f.kickoff_at:%Y-%m-%d %H:%M} UTC, "
                    f"odds API {e['kickoff']:%Y-%m-%d %H:%M} UTC",
                    details={"fixture_id": f.id, "scorito": f.kickoff_at.isoformat(),
                             "odds_api": e["kickoff"].isoformat()},
                )  # fmt: skip
            if f.round_id is not None:
                prev = first_kickoff.get(f.round_id)
                first_kickoff[f.round_id] = min(prev, e["kickoff"]) if prev else e["kickoff"]
        alerts.resolve(session, "kickoff_mismatch", keep=mismatched)
        late = set()
        for round_id, kickoff in first_kickoff.items():
            rnd = session.get(m.Round, round_id)
            if rnd.deadline_at and rnd.deadline_at > kickoff:
                key = f"round:{rnd.number}"
                late.add(key)
                alerts.raise_alert(
                    session, "deadline_after_kickoff", key,
                    f"Round {rnd.number}: Scorito's deadline {rnd.deadline_at:%Y-%m-%d %H:%M} "
                    f"UTC is after the first kickoff the odds API lists "
                    f"({kickoff:%Y-%m-%d %H:%M} UTC)",
                    severity="critical",
                    details={"round": rnd.number, "deadline": rnd.deadline_at.isoformat(),
                             "first_kickoff": kickoff.isoformat()},
                )  # fmt: skip
        alerts.resolve(session, "deadline_after_kickoff", keep=late)
        report.counts["rounds_checked"] = len(first_kickoff)
        return report


class OddsQuotes(Parser):
    adapter = web.ODDS_QUOTES
    version = 1
    provenance = "odds_api"

    def parse(self, body: bytes, params: dict[str, Any]) -> list[dict[str, Any]]:
        events = _events(body)
        quotes = []
        for e in events:
            for book in e.get("bookmakers") or []:
                for market in book.get("markets") or []:
                    for outcome in market.get("outcomes") or []:
                        point = outcome.get("point")
                        quotes.append(
                            {
                                "home": e["home_team"],
                                "away": e["away_team"],
                                "kickoff": utc(e["commence_time"]),
                                "bookmaker": book.get("key"),
                                "market_type": market["key"],
                                "selection": outcome["name"],
                                "line": None if point is None else Decimal(str(point)),
                                "decimal_odds": Decimal(str(outcome["price"])),
                            }
                        )
        return quotes

    def apply(self, session: Session, parsed, ctx: Context) -> Report:
        report = Report()
        season = _current_season(session, ctx.observed_at)
        fixtures = Fixtures(session, season.id)
        # Idempotent per payload: a reparse replaces this payload's quotes.
        session.execute(delete(m.OddsQuote).where(m.OddsQuote.raw_payload_id == ctx.raw.id))
        rows = []
        for q in parsed:
            f = fixtures.find(q["home"], q["away"], q["kickoff"])
            if f is None:
                report.pending["fixture"] += 1
                continue
            rows.append(
                m.OddsQuote(
                    fixture_id=f.id,
                    source="odds-api",
                    bookmaker=q["bookmaker"],
                    market_type=q["market_type"],
                    selection=q["selection"],
                    line=q["line"],
                    decimal_odds=q["decimal_odds"],
                    fetched_at=ctx.raw.fetched_at,
                    **ctx.stamp(),
                )
            )
        session.add_all(rows)
        report.counts["quotes"] = len(rows)
        return report
