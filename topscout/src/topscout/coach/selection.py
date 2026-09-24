"""The squad picker: a user's 18 without a Scorito sync, for friends who only use the
Scorito app. TopScout tracks the squad, not each round's lineup (owner, 2026-09-24):
nobody reports what they fielded every round, and Scorito gets nothing back."""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.coach import teams
from topscout.coach.sync import SyncError
from topscout.core import models as m


def selection_for(session: Session, team: m.Team, rnd: m.Round, now: datetime) -> m.RoundSelection:
    row = session.scalar(
        select(m.RoundSelection).where(
            m.RoundSelection.team_id == team.id, m.RoundSelection.round_id == rnd.id
        )
    )
    if row is None:
        row = m.RoundSelection(
            user_id=team.user_id, team_id=team.id, round_id=rnd.id, status="recommended",
            updated_at=now,
        )  # fmt: skip
        session.add(row)
        session.flush()
    return row


def set_squad(
    session: Session, user_id: int, player_ids: list[int], now: datetime, *, source: str = "manual"
) -> tuple[m.TeamRoster, bool]:
    """The squad picker: the user's 18, checked for size and positions. Budget and the
    club limit are not checked: prices and clubs move after a squad is locked in."""
    rnd = teams.next_round(session, now) or teams.last_round(session, now)
    if rnd is None:
        raise SyncError("Er is geen seizoen actief.")
    rules = teams.ruleset_for(session, rnd.season_id)
    ids = sorted(set(player_ids))
    listings = teams.listings_for(session, rnd.season_id, ids, now)
    unknown = [p for p in ids if p not in listings]
    per_pos = Counter(listings[p].position for p in ids if p in listings)
    if unknown or len(ids) != rules.squad_size or per_pos != Counter(rules.positions):
        need = ", ".join(f"{n} {pos}" for pos, n in rules.positions.items())
        raise SyncError(f"Kies precies {rules.squad_size} spelers: {need}.")
    team = teams.team_for(session, user_id, rnd.season_id)
    return teams.commit_roster(
        session, team, ids, source=source, effective_round=rnd.number, now=now
    )
