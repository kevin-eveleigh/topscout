"""The "Vorige ronde" card on Deze week: the team's latest round whose deadline has passed,
the user's points next to the advice's, the advice player by player on the official
points, and what the user fielded differently."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from engine.prediction import points as prediction_points_for
from topscout.coach import labels, lineup, results, round_selection, teams
from topscout.coach.recommend import match_of_the_week
from topscout.core import models as m


def view(session: Session, team: m.Team, now: datetime) -> dict | None:
    sel = round_selection.last_played(session, team.id, now)
    if sel is None:
        return None
    num = lambda v: float(v) if v is not None else None  # noqa: E731
    rnd = session.get(m.Round, sel.round_id)
    entered = bool(round_selection.roles(session, sel))
    toto, extra = prediction_points_for(teams.ruleset_for(session, rnd.season_id))
    motw = match_of_the_week(session, rnd)
    return {
        "round": rnd.number,
        "status": sel.status,
        # All its matches played (or Scorito called it definitive). Not `status == "scored"`:
        # a round nobody synced keeps its selection `recommended` after it is scored.
        "done": results.complete(session, rnd, now),
        "unconfirmed": sel.unconfirmed,
        "points_actual": num(sel.points_actual),
        "prediction_points": sel.prediction_points,
        "recommended_points": num(sel.recommended_points),
        "recommended_prediction_points": sel.recommended_prediction_points,
        "advice": past_advice(session, team, sel, rnd),
        "entered": entered,
        "source": sel.source if entered else None,
        # The entered prediction on the score so far, like the advice's (`advice`).
        "prediction_points_live": results.prediction_score(
            sel.prediction, motw, toto, extra, live=True
        )
        if entered
        else None,
        "differences": labels.named(
            session,
            lineup.compare(
                session,
                rnd,
                team.season_id,
                sel,
                round_selection.judged_advice(session, team.id, rnd, sel),
                points=True,
            ),
            {},
            team.season_id,
            rnd.deadline_at,
        ),
    }


def past_advice(session: Session, team: m.Team, sel: m.RoundSelection, rnd: m.Round) -> dict | None:
    """The advice a past round is judged against, player by player on the official points:
    what each counted (the bench at its weight, the captain at his factor), or None while
    his club still has a match to play."""
    rec = round_selection.judged_advice(session, team.id, rnd, sel)
    if rec is None:
        return None
    rules = teams.ruleset_for(session, rnd.season_id)
    ids = [*rec.starters, *rec.bench]
    meta = labels.players(session, ids, rnd.deadline_at, team.season_id)
    counted = results.counter(session, rnd, team.season_id, ids)

    def line(pid: int, role: str) -> dict:
        captain = pid == rec.captain_player_id
        points = counted(pid, role, captain)
        return {"player_id": pid, **meta[pid], "role": role, "captain": captain, "points": points}

    pos = {"GK": 0, "DEF": 1, "MID": 2, "FWD": 3}
    players = [line(p, "xi") for p in rec.starters] + [line(p, "bench") for p in rec.bench]
    players.sort(
        key=lambda x: (x["role"] != "xi", pos.get(x["position"], 9), -(x["points"] or 0), x["name"])
    )
    # The prediction on the score so far while the match is on: it becomes the final
    # points once Scorito closes the match (which can take a day).
    motw = match_of_the_week(session, rnd)
    toto, extra = prediction_points_for(rules)
    scored = motw is not None and motw.status in ("live", "played") and motw.home_score is not None
    return {
        "players": players,
        "prediction": labels.prediction(session, rec.prediction),
        "score": [motw.home_score, motw.away_score] if scored else None,
        "live": scored and motw.status != "played",
        "prediction_points": results.prediction_score(rec.prediction, motw, toto, extra, live=True),
    }
