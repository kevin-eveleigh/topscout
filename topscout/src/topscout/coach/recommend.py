"""The weekly recommendation: XI, bench, tribune and captain from the engine's lineup
model on the latest projection run, plus the match-of-the-week pick.

- xp is the only number the solver reads; captaincy is expected value (x2, x3 in the
  super-captain rounds).
- Deterministic (D9): the same run and roster give the same answer, and the lineup MILP
  is cross-checked against the engine's exact lineup oracle.
- The advice in a recommendation row (lineup, captain, prediction) never changes; a new
  row is written only when the answer changes. `checked_run_id` and the explanation
  (each player's xp and notes) follow the latest run that still gives the same answer.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from importlib.metadata import PackageNotFoundError, version

from sqlalchemy import select
from sqlalchemy.orm import Session

from engine.lineup import lineup
from engine.prediction import DIXON_COLES_RHO, pick
from engine.scoring import best_lineup
from topscout.coach import round_selection, teams, transfers
from topscout.core import models as m
from topscout.projections.explanation import Explanation

log = logging.getLogger(__name__)

try:
    ENGINE_VERSION = version("topscout-engine")
except PackageNotFoundError:  # pragma: no cover - a source checkout without metadata
    ENGINE_VERSION = "dev"


def _hash(data: dict) -> str:
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def match_of_the_week(session: Session, rnd: m.Round) -> m.Fixture | None:
    if rnd.scorito_match_of_week_id is None:
        return None
    return session.scalar(
        select(m.Fixture).where(m.Fixture.scorito_match_id == rnd.scorito_match_of_week_id)
    )


def prediction_for(session: Session, rnd: m.Round, run: m.ProjectionRun) -> dict | None:
    """The deterministic match-of-the-week pick from the run's goal rates, or None."""
    fixture = match_of_the_week(session, rnd)
    if fixture is None:
        return None
    rates = (run.params.get("fixture_rates") or {}).get(str(fixture.id))
    if not rates:
        return None
    rules = teams.ruleset_for(session, rnd.season_id)
    p = pick(float(rates[0]), float(rates[1]), rules)
    return {
        "fixture_id": fixture.id,
        "home_club_id": fixture.home_club_id,
        "away_club_id": fixture.away_club_id,
        "home": p.home,
        "away": p.away,
        "rates": [rates[0], rates[1]],
        "rates_from": rates[2],
        "rho": DIXON_COLES_RHO,
        # The club strengths behind "ratings" rates read xG at this weight (idea 8).
        "xg_weight": run.params.get("pick_xg_weight", 0.0),
        **{k: v for k, v in p.as_dict().items() if k not in ("home", "away")},
    }


def solve(session: Session, team: m.Team, rnd: m.Round, run: m.ProjectionRun) -> dict | None:
    """The answer for this team's current roster (a plain dict), or None without a
    roster or when the run doesn't cover the round."""
    roster = teams.current_roster(session, team.id)
    if roster is None or rnd.number not in (run.params.get("target_rounds") or []):
        return None
    squad = teams.roster_players(session, roster.id)
    rules = teams.ruleset_for(session, rnd.season_id)
    P = m.PlayerRoundProjection
    rows = {
        r.player_id: r
        for r in session.scalars(
            select(P).where(
                P.projection_run_id == run.id, P.round_id == rnd.id, P.player_id.in_(squad)
            )
        )
    }
    xp = {(p, rnd.number): rows[p].xp for p in rows}
    pool, gone = teams.squad_pool(session, run, [rnd.number], squad, xp)
    picked, info = lineup(pool, rules, squad, rnd.number)
    base = {
        "roster_id": roster.id,
        "run_id": run.id,
        "ruleset_version": rules.version,
        "ruleset_hash": rules.content_hash,
        "prediction": prediction_for(session, rnd, run),
        "players": {str(p): _explain(rows.get(p), p not in gone) for p in squad},
    }
    if picked is None:
        return {**base, "status": "no_lineup", "solver": info.status}
    oracle = best_lineup(pool, rules, squad, rnd.number)
    if oracle.units != picked.units:  # the MILP and the exact oracle must agree (D9)
        raise RuntimeError(f"lineup MILP {picked.units} != oracle {oracle.units} (team {team.id})")
    return {
        **base,
        "status": "ok",
        "starters": list(picked.starters),
        "bench": list(picked.bench),
        "tribune": list(picked.tribune),
        "captain": picked.captain,
        "captain_factor": rules.captain_factor_for(rnd.number),
        "expected_points": round(picked.units / (100 * rules.scale), 2),
    }


def _explain(row: m.PlayerRoundProjection | None, on_market: bool):
    if row is None:
        return {"xp": 0.0, "on_market": on_market}
    return {
        "xp": float(row.xp),
        "p_start": float(row.p_start or 0),
        "on_market": on_market,
        # The advice's copy of the projection's explanation: the lineup notes, the
        # availability, each match's chances and factors, and how the numbers were built.
        # Read back with `Explanation.of_advice` (coach/week.py, coach/explain.py).
        **Explanation.of(row.components).advice(),
    }


def _answer(result: dict) -> dict:
    """What makes two recommendations the same advice."""
    pred = result.get("prediction") or {}
    return {
        "status": result["status"],
        "roster_id": result["roster_id"],
        "starters": result.get("starters"),
        "bench": result.get("bench"),
        "captain": result.get("captain"),
        "prediction": [pred.get("fixture_id"), pred.get("home"), pred.get("away")],
        "ruleset_hash": result["ruleset_hash"],
    }


def latest(session: Session, team_id: int, round_id: int) -> m.Recommendation | None:
    R = m.Recommendation
    return session.scalars(
        select(R)
        .where(R.team_id == team_id, R.round_id == round_id)
        .order_by(R.created_at.desc(), R.id.desc())
        .limit(1)
    ).first()


def recommend(
    session: Session, team: m.Team, rnd: m.Round, run: m.ProjectionRun, now: datetime
) -> m.Recommendation | None:
    """Solve and store (when the answer changed) this team's recommendation."""
    result = solve(session, team, rnd, run)
    if result is None:
        return None
    answer_hash = _hash(_answer(result))
    # Golden-sub advice rides along in the explanation: it never changes the lineup
    # advice's identity (the answer hash), and follows the latest run like the xp.
    swap_advice = transfers.advise(session, team, rnd, run)
    previous = latest(session, team.id, rnd.id)
    if previous is not None and previous.answer_hash == answer_hash:
        previous.checked_run_id = run.id
        previous.checked_at = now
        previous.detail = {
            **previous.detail,
            "players": result["players"],
            "expected_points": result.get("expected_points"),
            "transfer": swap_advice,
        }
        rec = previous
    else:
        rec = m.Recommendation(
            user_id=team.user_id,
            team_id=team.id,
            round_id=rnd.id,
            roster_id=result["roster_id"],
            projection_run_id=run.id,
            checked_run_id=run.id,
            ruleset_version=result["ruleset_version"],
            ruleset_hash=result["ruleset_hash"],
            engine_version=ENGINE_VERSION,
            answer_hash=answer_hash,
            status=result["status"],
            starters=result.get("starters") or [],
            bench=result.get("bench") or [],
            tribune=result.get("tribune") or [],
            captain_player_id=result.get("captain"),
            prediction=result.get("prediction"),
            expected_points=(
                Decimal(str(result["expected_points"])) if "expected_points" in result else None
            ),
            detail={
                "players": result["players"],
                "expected_points": result.get("expected_points"),
                "transfer": swap_advice,
                "captain_factor": result.get("captain_factor"),
                **({"solver": result["solver"]} if "solver" in result else {}),
            },
            created_at=now,
            checked_at=now,
        )
        session.add(rec)
        session.flush()
    round_selection.advised(session, team, rnd, rec, result["roster_id"], now)
    return rec


@dataclass(frozen=True)
class AdviceChange:
    """What materially differs between two pieces of advice for one round: who came into
    and went out of the XI, the captain, the match-of-the-week score. Bench order and the
    tribune alone are not a change (owner, 2026-11-21)."""

    came_in: tuple[int, ...]
    went_out: tuple[int, ...]
    captain: tuple[int | None, int | None] | None  # (was, now) when it changed
    prediction: tuple[dict | None, dict | None] | None  # (was, now) when the score changed


def _score(pred: dict | None) -> tuple | None:
    return (pred.get("fixture_id"), pred.get("home"), pred.get("away")) if pred else None


def advice_change(was: m.Recommendation, now: m.Recommendation) -> AdviceChange | None:
    """The material change from `was` to `now`, or None. Advice without a lineup is never
    compared: there is nothing to tell."""
    if was.status != "ok" or now.status != "ok":
        return None
    came_in = tuple(p for p in now.starters if p not in was.starters)
    went_out = tuple(p for p in was.starters if p not in now.starters)
    captain = None
    if was.captain_player_id != now.captain_player_id:
        captain = (was.captain_player_id, now.captain_player_id)
    prediction = None
    if _score(was.prediction) != _score(now.prediction):
        prediction = (was.prediction, now.prediction)
    if not (came_in or went_out or captain or prediction):
        return None
    return AdviceChange(came_in, went_out, captain, prediction)


def teams_to_recommend(session: Session, season_id: int) -> list[int]:
    """Teams of active users with a roster this season."""
    return list(
        session.scalars(
            select(m.Team.id)
            .join(m.AppUser, m.AppUser.id == m.Team.user_id)
            .where(
                m.Team.season_id == season_id,
                m.AppUser.disabled_at.is_(None),
                select(m.TeamRoster.id).where(m.TeamRoster.team_id == m.Team.id).exists(),
            )
            .order_by(m.Team.id)
        )
    )
