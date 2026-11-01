"""What the user fielded in Scorito, told by hand (owner, 2026-10-26; docs/web.md "Jouw
opstelling"): "Advies gebruikt" copies the advice, or the user sets basis, bank, tribune,
the captain and the match-of-the-week prediction themselves. It is stored like a sync,
as the round's `round_selection` with its slots, with source `manual`; the newest of a
sync and an entry wins.

- Before the deadline an entry is `submitted`, after it `locked`; saving after the
  deadline scores the round for this team at once (also a round older than the 60-day
  rescoring window). An entry is never `unconfirmed`: it is the user's own word.
- Nothing entered means unknown, never "used the advice": such a round has the advice's
  points and no points of the user's.
- "Used the advice" is not stored: an entry is the advice when its XI, bench, captain
  and prediction equal the advice the round is judged on (the last before the
  deadline). An entry made before the advice changed then shows its differences.
- The round's 18: an earlier entry's or sync's, else the advice's, else the roster.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

import numpy as np
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from engine.prediction import points as prediction_points_for
from engine.prediction import scorelines
from engine.ruleset import POSITIONS
from topscout.coach import results, selection, sync, teams
from topscout.coach.recommend import match_of_the_week
from topscout.core import models as m


class LineupError(ValueError):
    """An entry that can't be saved, in words the user may see."""


def round_of(session: Session, user_id: int, number: int, now: datetime):
    """(team, round) for round `number` of the current season, or None when there is no
    such round or no team. Rounds after the next one can't be entered yet."""
    season = teams.current_season(session, now)
    if season is None:
        return None
    rnd = session.scalar(
        select(m.Round).where(m.Round.season_id == season.id, m.Round.number == number)
    )
    team = session.scalar(
        select(m.Team).where(m.Team.user_id == user_id, m.Team.season_id == season.id)
    )
    if rnd is None or team is None or rnd.deadline_at is None:
        return None
    upcoming = teams.next_round(session, now)
    if upcoming is not None and upcoming.season_id == season.id and rnd.number > upcoming.number:
        return None
    return team, rnd


def selection_of(session: Session, team: m.Team, rnd: m.Round) -> m.RoundSelection | None:
    return session.scalar(
        select(m.RoundSelection).where(
            m.RoundSelection.team_id == team.id, m.RoundSelection.round_id == rnd.id
        )
    )


def advice(
    session: Session, team: m.Team, rnd: m.Round, sel: m.RoundSelection | None
) -> m.Recommendation | None:
    """The advice the round is judged on (the last before its deadline), if it had one."""
    rec = None
    if sel is not None and sel.recommendation_id:
        rec = session.get(m.Recommendation, sel.recommendation_id)
    if rec is None:
        R = m.Recommendation
        rec = session.scalars(
            select(R)
            .where(R.team_id == team.id, R.round_id == rnd.id, R.created_at <= rnd.deadline_at)
            .order_by(R.created_at.desc(), R.id.desc())
            .limit(1)
        ).first()
    return rec if rec is not None and rec.status == "ok" else None


def roles_of(session: Session, sel: m.RoundSelection | None) -> dict[int, str]:
    if sel is None:
        return {}
    S = m.RoundSelectionSlot
    return dict(session.execute(select(S.player_id, S.role).where(S.selection_id == sel.id)).all())


def advice_roles(rec: m.Recommendation) -> dict[int, str]:
    return {
        **dict.fromkeys(rec.starters, "xi"),
        **dict.fromkeys(rec.bench, "bench"),
        **dict.fromkeys(rec.tribune, "tribune"),
    }


def squad(
    session: Session, team: m.Team, rnd: m.Round, sel: m.RoundSelection | None,
    rec: m.Recommendation | None,
) -> list[int]:  # fmt: skip
    size = teams.ruleset_for(session, rnd.season_id).squad_size
    roles = roles_of(session, sel)
    if len(roles) == size:
        return sorted(roles)
    if rec is not None:
        return sorted(advice_roles(rec))
    roster_id = sel.roster_id if sel is not None and sel.roster_id else None
    if roster_id is None:
        roster = teams.current_roster(session, team.id)
        roster_id = roster.id if roster else None
    return teams.roster_players(session, roster_id) if roster_id else []


def _score(pred: dict | None) -> dict[str, int] | None:
    return {"home": int(pred["home"]), "away": int(pred["away"])} if pred else None


def save(
    session: Session, team: m.Team, rnd: m.Round, xi: list[int], bench: list[int],
    captain: int | None, prediction: dict[str, int] | None, now: datetime,
    players: set[int] | None = None,
) -> m.RoundSelection:  # fmt: skip
    """Store what the user fielded; checked against the round's 18 (`players`, by default
    `squad`) and the ruleset."""
    rules = teams.ruleset_for(session, rnd.season_id)
    sel = selection_of(session, team, rnd)
    if players is None:
        players = set(squad(session, team, rnd, sel, advice(session, team, rnd, sel)))
    if len(set(xi)) != len(xi) or len(set(bench)) != len(bench) or set(xi) & set(bench):
        raise LineupError("Een speler staat er twee keer in.")
    if not set(xi) | set(bench) <= players:
        raise LineupError("Er staat een speler in die niet in je selectie zat.")
    if len(xi) != rules.starters or len(bench) != rules.bench:
        raise LineupError(f"Kies {rules.starters} basisspelers en {rules.bench} op de bank.")
    listings = teams.listings_for(session, rnd.season_id, xi, rnd.deadline_at)
    shape = Counter(listings[p].position for p in xi if p in listings)
    bounds = rules.formation_bounds
    if not all(bounds[pos][0] <= shape[pos] <= bounds[pos][1] for pos in POSITIONS):
        raise LineupError("Deze opstelling past niet in een toegestane formatie.")
    if captain not in xi:
        raise LineupError("Kies een kapitein uit je basis.")
    if prediction is not None and not all(
        0 <= prediction.get(k, -1) <= 20 for k in ("home", "away")
    ):
        raise LineupError("Een voorspelling is twee scores van 0 tot 20.")
    roles = {
        **dict.fromkeys(players, "tribune"), **dict.fromkeys(bench, "bench"),
        **dict.fromkeys(xi, "xi"),
    }  # fmt: skip
    sel = sel or selection.selection_for(session, team, rnd, now)
    sync.set_selection(session, sel, sel.roster_id, roles, captain, prediction)
    sel.prediction = _score(prediction)
    sel.source = "manual"
    sel.scored_at = None
    sel.updated_at = now
    if now < rnd.deadline_at:
        sel.status, sel.submitted_at, sel.locked_at = "submitted", now, None
    else:
        sel.status, sel.locked_at = "locked", now
        sel.submitted_at = sel.submitted_at or now
    session.flush()
    if now >= rnd.deadline_at:
        results.score_round(session, rnd, now, team_id=team.id)
    return sel


def use_advice(session: Session, team: m.Team, rnd: m.Round, now: datetime) -> m.RoundSelection:
    """The "Advies gebruikt" button: the advice as it stands (the last before the deadline)."""
    rec = advice(session, team, rnd, selection_of(session, team, rnd))
    if rec is None:
        raise LineupError("Er is geen advies voor deze ronde.")
    pred = _score(rec.prediction) if match_of_the_week(session, rnd) else None
    return save(session, team, rnd, list(rec.starters), list(rec.bench), rec.captain_player_id,
                pred, now, players=set(advice_roles(rec)))  # fmt: skip


def clear(session: Session, team: m.Team, rnd: m.Round, now: datetime) -> None:
    """The "Wissen" link: back to nothing entered (also forgets a sync's lineup for the round)."""
    sel = selection_of(session, team, rnd)
    if sel is None:
        return
    session.execute(delete(m.RoundSelectionSlot).where(m.RoundSelectionSlot.selection_id == sel.id))
    sel.status, sel.source, sel.captain_player_id, sel.prediction = "recommended", None, None, None
    sel.submitted_at = sel.locked_at = sel.scored_at = None
    sel.points_actual, sel.prediction_points, sel.unconfirmed = None, None, False
    sel.updated_at = now
    session.flush()


def compare(
    session: Session, rnd: m.Round, season_id: int, sel: m.RoundSelection | None,
    rec: m.Recommendation | None, *, points: bool, expected: bool = False,
) -> dict[str, Any] | None:  # fmt: skip
    """The entry against the advice: None when either is missing. With `points`, what
    each differing player counted on both sides (None while his club still plays). With
    `expected`, the same on the advice's expected points (a round still to play), the
    predictions' expected points from the pick's goal rates, and both lineups' totals."""
    roles = roles_of(session, sel)
    if not roles or rec is None:
        return None
    adv = advice_roles(rec)
    ids = sorted(
        p for p in set(roles) | set(adv)
        if roles.get(p) != adv.get(p)
        or (p == sel.captain_player_id) != (p == rec.captain_player_id)
    )  # fmt: skip
    counted = results.counter(session, rnd, season_id, ids) if points and ids else None
    xp = _expected_points(session, rnd, rec) if expected else None
    players = []
    for p in ids:
        mine, theirs = roles.get(p, "tribune"), adv.get(p, "tribune")
        cap, adv_cap = p == sel.captain_player_id, p == rec.captain_player_id
        players.append({
            "player_id": p, "role": mine, "captain": cap, "advice_role": theirs,
            "advice_captain": adv_cap,
            "points": counted(p, mine, cap) if counted else None,
            "advice_points": counted(p, theirs, adv_cap) if counted else None,
            **({"expected": round(xp(p, mine, cap), 1),
                "advice_expected": round(xp(p, theirs, adv_cap), 1)} if xp else {}),
        })  # fmt: skip
    mine_pred, adv_pred = _score(sel.prediction), _score(rec.prediction)
    has_motw = match_of_the_week(session, rnd) is not None
    pred = {"mine": mine_pred, "advice": adv_pred} if has_motw and mine_pred != adv_pred else None
    out = {"same": not players and pred is None, "players": players, "prediction": pred}
    if xp:
        rules = teams.ruleset_for(session, rnd.season_id)
        ev = (lambda s: _prediction_expected(rules, rec.prediction, s)) if has_motw else None
        if pred and ev:
            pred["expected"], pred["advice_expected"] = ev(mine_pred), ev(adv_pred)
        squad_ids = set(roles) | set(adv)
        out["expected"] = {
            side: round(
                sum(xp(p, r.get(p, "tribune"), p == cap) for p in squad_ids)
                + ((ev(score) or 0) if ev else 0),
                1,
            )
            for side, r, cap, score in (
                ("mine", roles, sel.captain_player_id, mine_pred),
                ("advice", adv, rec.captain_player_id, adv_pred),
            )
        }
    return out


def _expected_points(session: Session, rnd: m.Round, rec: m.Recommendation):
    """A player's expected points in a lineup, from the advice's projection (`xp`), at
    his role's weight as the round is scored (`results.weight`)."""
    rules = teams.ruleset_for(session, rnd.season_id)
    factor = rules.captain_factor_for(rnd.number)
    xps = {int(k): float(d.get("xp") or 0) for k, d in rec.detail.get("players", {}).items()}

    def expected(pid: int, role: str, captain: bool) -> float:
        return xps.get(pid, 0.0) * float(results.weight(rules, factor, role, captain))

    return expected


def _prediction_expected(rules, pick: dict | None, score: dict[str, int] | None) -> float | None:
    """A prediction's expected points on the scoreline distribution the pick came from
    (`engine.prediction`): 0 without a prediction, None without the pick's goal rates."""
    rates = (pick or {}).get("rates")
    if not rates:
        return None
    if score is None:
        return 0.0
    joint = scorelines(float(rates[0]), float(rates[1]))
    h, a = score["home"], score["away"]
    if max(h, a) >= joint.shape[0]:
        return 0.0
    toto, extra = prediction_points_for(rules)
    home_win, draw = float(np.tril(joint, -1).sum()), float(np.trace(joint))
    p_outcome = home_win if h > a else draw if h == a else float(np.triu(joint, 1).sum())
    return round(toto * p_outcome + extra * float(joint[h, a]), 1)


def history(session: Session, team: m.Team, now: datetime) -> dict[str, Any]:
    """Every round of the team's season whose deadline has passed, newest first: the
    user's points (lineup + prediction) next to the advice's, and a season comparison
    over the finished rounds that have both (like for like)."""
    rounds = session.scalars(
        select(m.Round)
        .where(m.Round.season_id == team.season_id, m.Round.deadline_at <= now)
        .order_by(m.Round.number.desc())
    ).all()
    out, mine_total, adv_total, counted, used = [], 0.0, 0.0, 0, 0
    for rnd in rounds:
        sel = selection_of(session, team, rnd)
        rec = advice(session, team, rnd, sel)
        entered = bool(roles_of(session, sel))
        done = results.complete(session, rnd, now)
        cmp = compare(session, rnd, team.season_id, sel, rec, points=True)
        mine = (
            float(sel.points_actual) + (sel.prediction_points or 0)
            if entered and sel.points_actual is not None
            else None
        )
        adv = (
            float(sel.recommended_points) + (sel.recommended_prediction_points or 0)
            if sel is not None and sel.recommended_points is not None
            else None
        )
        if done and mine is not None and adv is not None:
            mine_total, adv_total, counted = mine_total + mine, adv_total + adv, counted + 1
            used += bool(cmp and cmp["same"])
        out.append({
            "round": rnd.number, "done": done, "entered": entered, "has_advice": rec is not None,
            "source": sel.source if entered else None,
            "unconfirmed": bool(sel and sel.unconfirmed),
            "same_as_advice": cmp["same"] if cmp else None,
            "points": mine, "advice_points": adv, "differences": cmp,
        })  # fmt: skip
    return {
        "rounds": out,
        "compared": counted,
        "advice_used": used,
        "points": mine_total if counted else None,
        "advice_points": adv_total if counted else None,
    }
