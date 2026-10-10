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
from datetime import datetime
from decimal import Decimal
from importlib.metadata import PackageNotFoundError, version

from sqlalchemy import select
from sqlalchemy.orm import Session

from engine.lineup import lineup
from engine.pool import Player, Pool
from engine.prediction import DIXON_COLES_RHO, pick
from engine.scoring import best_lineup
from topscout.coach import teams, transfers
from topscout.core import models as m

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
    listings = teams.listings_for(session, rnd.season_id, squad, run.as_of)
    P = m.PlayerRoundProjection
    rows = {
        r.player_id: r
        for r in session.scalars(
            select(P).where(
                P.projection_run_id == run.id, P.round_id == rnd.id, P.player_id.in_(squad)
            )
        )
    }
    missing = [p for p in squad if p not in listings]
    if missing:
        raise ValueError(f"team {team.id}: players without any listing {missing}")
    pool = Pool.build(
        [Player(p, listings[p].position, listings[p].club_id, listings[p].price) for p in squad],
        [rnd.number],
        {(p, rnd.number): rows[p].xp for p in squad if p in rows},
    )
    picked, info = lineup(pool, rules, squad, rnd.number)
    base = {
        "roster_id": roster.id,
        "run_id": run.id,
        "ruleset_version": rules.version,
        "ruleset_hash": rules.content_hash,
        "prediction": prediction_for(session, rnd, run),
        "players": {str(p): _explain(rows.get(p), listings[p], run.as_of) for p in squad},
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


def _explain(row: m.PlayerRoundProjection | None, listing: m.MarketListing, as_of: datetime):
    on_market = listing.valid_from <= as_of and (
        listing.valid_to is None or listing.valid_to > as_of
    )
    if row is None:
        return {"xp": 0.0, "on_market": on_market}
    comp = row.components or {}
    notes = [f["lineup"] for f in comp.get("fixtures", []) if f.get("lineup")]
    return {
        "xp": float(row.xp),
        "p_start": float(row.p_start or 0),
        "on_market": on_market,
        **({"availability": comp["availability"]} if comp.get("availability") else {}),
        **({"lineup": notes} if notes else {}),
        # How the model built these numbers (coach/explain.py reads it back).
        **({"why": comp["why"]} if comp.get("why") else {}),
        # Per fixture: start and sub chance and the factors (attack, clean sheet,
        # conceded, result) against the club's average match; the web app's detail.
        "fixtures": [
            {
                "id": f["fixture"],
                "p_start": f.get("p_start"),
                "p_sub": f.get("p_sub"),
                "mult": f.get("mult"),
            }
            for f in comp.get("fixtures", [])
        ],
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
    if rnd.deadline_at is not None and now < rnd.deadline_at:
        selection = session.scalar(
            select(m.RoundSelection).where(
                m.RoundSelection.team_id == team.id, m.RoundSelection.round_id == rnd.id
            )
        )
        if selection is None:
            selection = m.RoundSelection(
                user_id=team.user_id,
                team_id=team.id,
                round_id=rnd.id,
                status="recommended",
                roster_id=result["roster_id"],
                updated_at=now,
            )
            session.add(selection)
        selection.recommendation_id = rec.id  # the last advice before the deadline
        session.flush()
    return rec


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
