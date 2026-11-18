"""The squad picker: a user's 18 without a Scorito sync, for friends who only use the
Scorito app; Scorito gets nothing back. What they fielded each round is the round
selection (`coach/round_selection.py`, owner 2026-10-26)."""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from sqlalchemy.orm import Session

from topscout.coach import teams
from topscout.coach.sync import SyncError
from topscout.core import models as m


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
