"""What is known right now about who plays: for each of a user's players in a round, the
confirmed lineup's verdict, else the predicted one (core.lineups), plus injury status.
The T-30, captain and captain-news alerts read this at send time."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.core import lineups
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
    # The verdicts of the newest covering confirmed and predicted lineups of his side
    # (core.lineups): starting | bench | absent | not_starting; None without one.
    confirmed: str | None
    predicted: str | None
    availability: str | None  # doubtful | out (from availability_state), None if fine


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
    sides = lineups.load(session, [f.id for f in fixtures], until=at)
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
            confirmed = sides.latest(f.id, side, "confirmed", at)
            predicted = sides.latest(f.id, side, "predicted", at)
            conf = confirmed.verdict(pid) if confirmed else None
            pred = predicted.verdict(pid) if predicted else None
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
