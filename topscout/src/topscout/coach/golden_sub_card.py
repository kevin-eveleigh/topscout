"""The golden-sub card on Deze week: the stored advice (`coach/transfers.py`) as the page
shows it, with each player's name and what the model assumes about one who is not fully
available, checked against the golden subs the user has used now."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.coach import labels, teams
from topscout.core import models as m


def view(
    session: Session,
    team: m.Team,
    roster: m.TeamRoster,
    rnd: m.Round,
    advice: dict | None,
    now: datetime,
) -> dict | None:
    """The card for a team's stored advice, or None without one."""
    if not advice:
        return None
    return _against_subs_used(
        session, team, roster, rnd, _named(session, advice, now, team.season_id)
    )


def _named(session: Session, advice: dict, now: datetime, season_id: int) -> dict:
    """The stored advice with names: the best plan and the next-best ones."""
    best = {k: advice.get(k) for k in ("status", "gain_points", "swaps")}
    # Recommendations stored before the options existed hold only the best plan.
    options = advice.get("options", [best] if advice.get("swaps") else [])
    ids = [p for o in options for s in o["swaps"] for p in (s["out"], s["in"])]
    meta = labels.players(session, ids, now, season_id)
    # What the model assumes about a player who is not fully available (the label under
    # his name): the same effective state the model and the alerts read.
    states = {
        a.player_id: a
        for a in session.scalars(
            select(m.AvailabilityState).where(
                m.AvailabilityState.player_id.in_(ids), m.AvailabilityState.status != "available"
            )
        )
    }

    def player(pid: int) -> dict:
        return {
            "player_id": pid,
            **meta.get(pid, labels.UNKNOWN),
            "availability": labels.availability(states.get(pid)),
        }

    return {
        "subs_left": advice["subs_left"],
        "subs_used_known": advice["subs_used_known"],
        "bonus": advice.get("bonus", 250),
        "options": [
            {
                "gain_points": o.get("gain_points") or 0.0,
                "exact": o.get("status") in ("optimal", "no_subs_left"),
                "swaps": [
                    {"round": s["round"], "out": player(s["out"]), "in": player(s["in"])}
                    for s in o["swaps"]
                ],
            }
            for o in options
        ],
        "exact": advice.get("status") in ("optimal", "no_subs_left"),
    }


def _against_subs_used(
    session: Session, team: m.Team, roster: m.TeamRoster, rnd: m.Round, card: dict
) -> dict:
    """The card against the subs used now: a count the user just gave shows at once, and
    advice solved for a different count shows no plans until the re-solve."""
    count = teams.ruleset_for(session, team.season_id).half_for(rnd.number).golden_subs.count
    used = teams.golden_subs_used(session, team, roster, rnd.number)
    left = max(0, count - (used or 0))
    stale = card["subs_left"] != left
    return {
        **card,
        "count": count,
        "subs_left": left,
        "subs_used_known": used is not None,
        "recomputing": stale,
        "options": [] if stale else card["options"],
    }
