"""What a user tells TopScout directly, without a Scorito sync: "I used the
recommendation" (one tap) and the squad picker for friends who only use the Scorito app.

A later sync always overrides either: it is what Scorito actually holds.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from sqlalchemy import delete, select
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


def use_recommendation(
    session: Session, user_id: int, recommendation_id: int, now: datetime
) -> m.RoundSelection:
    rec = session.get(m.Recommendation, recommendation_id)
    if rec is None or rec.user_id != user_id or rec.status != "ok":
        raise SyncError("Dit advies bestaat niet (meer).")
    team = session.get(m.Team, rec.team_id)
    current = teams.current_roster(session, team.id)
    if current is None or current.id != rec.roster_id:
        raise SyncError("Dit advies hoort bij een oudere selectie. Vernieuw de pagina.")
    rnd = session.get(m.Round, rec.round_id)
    row = selection_for(session, team, rnd, now)
    session.execute(delete(m.RoundSelectionSlot).where(m.RoundSelectionSlot.selection_id == row.id))
    roles = {**dict.fromkeys(rec.starters, "xi"), **dict.fromkeys(rec.bench, "bench"),
             **dict.fromkeys(rec.tribune, "tribune")}  # fmt: skip
    session.add_all(
        m.RoundSelectionSlot(selection_id=row.id, player_id=p, role=r)
        for p, r in sorted(roles.items())
    )
    row.roster_id = rec.roster_id
    row.captain_player_id = rec.captain_player_id
    if rec.prediction:
        row.prediction = {"home": rec.prediction["home"], "away": rec.prediction["away"]}
    row.source = "recommendation"
    row.sync_id = None
    row.recommendation_id = rec.id if now < rnd.deadline_at else row.recommendation_id or rec.id
    row.scored_at = None
    row.updated_at = now
    if now < rnd.deadline_at:
        row.status, row.submitted_at = "submitted", now
    else:
        row.status, row.locked_at = "locked", now
        row.submitted_at = row.submitted_at or now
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
