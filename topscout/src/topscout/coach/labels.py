"""Names for the coach pages: a player's name, club and position, a club's short name, and
the advice's match-of-the-week prediction with its clubs."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.coach import teams
from topscout.core import models as m

UNKNOWN = {"name": "?", "club": None, "position": "?"}


def clubs(session: Session) -> dict[int, str]:
    """club id -> short name."""
    return dict(session.execute(select(m.Club.id, m.Club.short_name)).all())


def players(session: Session, player_ids, at: datetime, season_id: int) -> dict[int, dict]:
    """player id -> name, club and position as listed at `at`."""
    ids = sorted(set(player_ids))
    if not ids:
        return {}
    listings = teams.listings_for(session, season_id, ids, at)
    names = dict(
        session.execute(select(m.Player.id, m.Player.name).where(m.Player.id.in_(ids))).all()
    )
    short = clubs(session)
    return {
        p: {
            "name": names.get(p, "?"),
            "club": short.get(listings[p].club_id) if p in listings else None,
            "position": listings[p].position if p in listings else "?",
        }
        for p in ids
    }


def named(
    session: Session, cmp: dict | None, info: dict, season_id: int, at: datetime
) -> dict | None:
    """A comparison (`lineup.compare`) with each player's name, club and position."""
    if cmp is None:
        return None
    missing = [p["player_id"] for p in cmp["players"] if p["player_id"] not in info]
    names = {**players(session, missing, at, season_id), **info}
    return {
        **cmp,
        "players": [{**p, **names.get(p["player_id"], UNKNOWN)} for p in cmp["players"]],
    }


def prediction(session: Session, pred: dict | None) -> dict | None:
    """The advice's match-of-the-week prediction, with its clubs and kickoff."""
    if not pred:
        return None
    fixture = session.get(m.Fixture, pred["fixture_id"])
    short = clubs(session)
    return {
        "home_club": short.get(pred["home_club_id"], "?"),
        "away_club": short.get(pred["away_club_id"], "?"),
        "kickoff_at": fixture.kickoff_at if fixture else None,
        "home": pred["home"],
        "away": pred["away"],
        "p_outcome": pred.get("p_outcome"),
        "p_exact": pred.get("p_exact"),
        "expected_points": pred.get("expected_points"),
    }


def availability(state: m.AvailabilityState | None) -> dict | None:
    """How a player's availability shows on a card (Deze week, the golden-sub plans):
    status, reason and expected return. None without a state."""
    if state is None:
        return None
    return {
        "status": state.status,
        "reason": state.reason,
        "expected_return": state.expected_return.isoformat() if state.expected_return else None,
    }
