"""What is known right now about who plays: for each of a user's players in a round,
started / bench / out from a confirmed lineup, else the predicted role, plus injury
status. The T-30 alert reads this at send time."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.ingest.parsers.lineups import is_placeholder


@dataclass(frozen=True)
class PlayerCall:
    player_id: int
    name: str
    club: str
    fixture_id: int | None
    kickoff_at: datetime | None
    first_match: bool
    # confirmed: starting | bench | out; otherwise None
    confirmed: str | None
    # predicted: starting | bench | absent | None (no prediction)
    predicted: str | None
    availability: str | None  # doubtful | out (from availability_state), None if fine


def _latest_lineups(
    session: Session, fixture_ids: list[int], kind: str
) -> dict[int, list[m.Lineup]]:
    """Per fixture, the latest lineup of this kind per source, newest first."""
    rows = session.scalars(
        select(m.Lineup)
        .where(m.Lineup.fixture_id.in_(fixture_ids), m.Lineup.kind == kind)
        .order_by(m.Lineup.observed_at.desc(), m.Lineup.id.desc())
    ).all()
    out: dict[int, list[m.Lineup]] = {}
    seen = set()
    for row in rows:
        if (row.fixture_id, row.source) in seen:
            continue
        seen.add((row.fixture_id, row.source))
        out.setdefault(row.fixture_id, []).append(row)
    return out


def _roles(session: Session, lineup: m.Lineup, side: str) -> dict[int, str]:
    return dict(
        session.execute(
            select(m.LineupPlayer.player_id, m.LineupPlayer.role).where(
                m.LineupPlayer.lineup_id == lineup.id,
                m.LineupPlayer.side == side,
                m.LineupPlayer.player_id.is_not(None),
            )
        ).all()
    )


def calls(session: Session, rnd: m.Round, player_ids: list[int], at: datetime) -> list[PlayerCall]:
    fixtures = [
        f
        for f in session.scalars(select(m.Fixture).where(m.Fixture.round_id == rnd.id))
        if f.status != "postponed"
    ]
    real = [f.kickoff_at for f in fixtures if not is_placeholder(f.kickoff_at)]
    first = min(real) if real else None
    by_club: dict[int, tuple[m.Fixture, str]] = {}
    for f in sorted(fixtures, key=lambda f: f.kickoff_at):
        by_club.setdefault(f.home_club_id, (f, "home"))
        by_club.setdefault(f.away_club_id, (f, "away"))
    ids = [f.id for f in fixtures]
    confirmed = _latest_lineups(session, ids, "confirmed")
    predicted = _latest_lineups(session, ids, "predicted")
    names = dict(
        session.execute(select(m.Player.id, m.Player.name).where(m.Player.id.in_(player_ids))).all()
    )
    clubs = {c.id: c.short_name for c in session.scalars(select(m.Club))}
    ML = m.MarketListing
    club_of: dict[int, int] = {}
    for pid, club_id in session.execute(
        select(ML.player_id, ML.club_id)
        .where(ML.player_id.in_(player_ids), ML.season_id == rnd.season_id, ML.valid_from <= at)
        .order_by(ML.valid_from)
    ):
        club_of[pid] = club_id
    states = {
        s.player_id: s.status
        for s in session.scalars(
            select(m.AvailabilityState).where(m.AvailabilityState.player_id.in_(player_ids))
        )
        if s.status != "available"
    }
    out = []
    for pid in player_ids:
        club = club_of.get(pid)
        fx = by_club.get(club) if club is not None else None
        conf = pred = None
        if fx is not None:
            f, side = fx
            for lu in confirmed.get(f.id, []):
                roles = _roles(session, lu, side)
                if sum(r == "starting" for r in roles.values()) >= 8:  # this side is covered
                    conf = roles.get(pid, "out")
                    break
            for lu in predicted.get(f.id, []):
                roles = _roles(session, lu, side)
                if sum(r == "starting" for r in roles.values()) >= 8:
                    pred = roles.get(pid, "absent")
                    break
        out.append(
            PlayerCall(
                player_id=pid,
                name=names.get(pid, "?"),
                club=clubs.get(club, "?"),
                fixture_id=fx[0].id if fx else None,
                kickoff_at=fx[0].kickoff_at if fx else None,
                first_match=bool(fx and first and fx[0].kickoff_at == first),
                confirmed=conf,
                predicted=pred,
                availability=states.get(pid),
            )
        )
    return sorted(out, key=lambda c: (c.kickoff_at is None, c.kickoff_at or at, c.club, c.name))
