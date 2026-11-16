"""Ideas 8 and 9: expected goals from FotMob (docs/backtest.md, pre-registered 2026-10-10).

- `ratings_check`: idea 8's numbers per w. As of each round's deadline, the club
  strengths fitted on (1 - w) x goals + w x xG; the log likelihood of that round's actual
  scores under them (independent Poisson, as the fit assumes); and, reported only, the
  match-of-the-week points of the pick from the live pick's rates (odds where there are
  any, else the ratings).
- `attack_check`: idea 9's number per v. As of each deadline, every player who played
  in the round: the squared error between his projected attack points for his role
  (the per-start or per-sub attack rate times the fixture's attack multiplier) and the
  attack points he scored.

Nothing is stored. Rounds are built once and every grid value is scored on them.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import replace

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from engine.prediction import DIXON_COLES_RHO, pick
from engine.prediction import points as pick_points
from engine.ruleset import load_ruleset
from topscout.core import models as m
from topscout.projections import model as v3
from topscout.projections.asof import COMPONENTS, build_inputs
from topscout.projections.explanation import Explanation

W_GRID = tuple(round(0.1 * i, 1) for i in range(11))
V_GRID = (0.0, 0.25, 0.5, 0.75, 1.0)
ATTACK = COMPONENTS["attack"]


def _rounds(session: Session, season: m.Season, numbers: range | None) -> list[m.Round]:
    stmt = select(m.Round).where(m.Round.season_id == season.id, m.Round.deadline_at.is_not(None))
    if numbers is not None:
        stmt = stmt.where(m.Round.number.in_(list(numbers)))
    return list(session.scalars(stmt.order_by(m.Round.number)))


def _log_poisson(k: int, lam: float) -> float:
    return k * math.log(lam) - lam - math.lgamma(k + 1)


def ratings_check(
    session: Session, season: m.Season, numbers: range | None, grid=W_GRID, base=None
) -> dict[float, dict]:
    """Per w: log likelihood, matches, pick points and exact scores, over the played
    matches of the given rounds (all rounds when `numbers` is None)."""
    base = base or v3.Params()
    F = m.Fixture
    actual = {
        r.id: (r.home_score, r.away_score)
        for r in session.execute(
            select(F.id, F.home_score, F.away_score).where(
                F.season_id == season.id, F.status == "played"
            )
        )
    }
    try:  # the pick's points are reported only, so a season without rules skips them
        rules = load_ruleset(season.slug)
        toto, extra = pick_points(rules)
    except FileNotFoundError:
        rules = None
    out = {w: {"log_likelihood": 0.0, "matches": 0, "points": 0, "exact": 0} for w in grid}
    for rnd in _rounds(session, season, numbers):
        inputs = build_inputs(session, season, rnd.deadline_at, (rnd.number,))
        target = [
            f
            for f in inputs.fixtures
            if f.season_id == season.id and f.round_number == rnd.number and f.id in actual
        ]
        if not target:
            continue
        for w in grid:
            params = replace(base, xg_weight=w)
            ratings = v3.fit_ratings(list(inputs.fixtures), inputs.as_of, params, season.id)
            rates = v3.fixture_rates(inputs, params)
            acc = out[w]
            for f in target:
                h, a = actual[f.id]
                lh, la = ratings.rates(f.home_club_id, f.away_club_id)
                acc["log_likelihood"] += _log_poisson(h, lh) + _log_poisson(a, la)
                acc["matches"] += 1
                if rules is None:
                    continue
                ph, pa, _ = rates[str(f.id)]
                p = pick(float(ph), float(pa), rules, DIXON_COLES_RHO)
                if (p.home > p.away) == (h > a) and (p.home == p.away) == (h == a):
                    acc["points"] += toto
                    if (p.home, p.away) == (h, a):
                        acc["points"] += extra
                        acc["exact"] += 1
    for acc in out.values():
        acc["log_likelihood"] = round(acc["log_likelihood"], 3)
    return out


def _attack_scored(session: Session, season: m.Season, rnd: m.Round) -> dict:
    """(fixture, player) -> (started, attack points) for everyone who played the round."""
    A, B, F = m.Appearance, m.PointsBreakdown, m.Fixture
    rows = session.execute(
        select(A.id, A.fixture_id, A.player_id, A.started)
        .join(F, F.id == A.fixture_id)
        .where(F.round_id == rnd.id, F.status == "played", A.minutes > 0)
    ).all()
    points: dict[int, int] = defaultdict(int)
    for aid, pts in session.execute(
        select(B.appearance_id, B.points).where(
            B.appearance_id.in_([r.id for r in rows]), B.points_type.in_(ATTACK)
        )
    ):
        points[aid] += pts
    return {(r.fixture_id, r.player_id): (r.started, points[r.id]) for r in rows}


def attack_check(
    session: Session, season: m.Season, numbers: range | None, grid=V_GRID, base=None
) -> dict[float, dict]:
    """Per v: the mean squared error of the projected attack points per appearance."""
    base = base or v3.Params()
    out = {v: {"squared_error": 0.0, "appearances": 0} for v in grid}
    for rnd in _rounds(session, season, numbers):
        scored = _attack_scored(session, season, rnd)
        if not scored:
            continue
        inputs = build_inputs(session, season, rnd.deadline_at, (rnd.number,))
        for v in grid:
            acc = out[v]
            for proj in v3.project(inputs, replace(base, attack_xg_weight=v)):
                explanation = Explanation.of(proj.components)
                basis = explanation.basis
                if basis is None or basis.per_start is None:
                    continue
                for match in explanation.matches:
                    hit = scored.get((match.fixture_id, proj.player_id))
                    if hit is None:
                        continue
                    started, actual = hit
                    predicted = basis.attack(match, started)
                    acc["squared_error"] += (predicted - actual) ** 2
                    acc["appearances"] += 1
    for acc in out.values():
        n = acc["appearances"]
        acc["mse"] = round(acc["squared_error"] / n, 4) if n else None
        del acc["squared_error"]
    return out


def coverage(session: Session) -> list[dict]:
    """Per season: fixtures played and with team xG; appearances with minutes and with
    a matched FotMob row (pre-registered: reported before any idea runs)."""
    F, A, X, AX = m.Fixture, m.Appearance, m.FixtureXg, m.AppearanceXg
    out = []
    for season in session.scalars(select(m.Season).order_by(m.Season.year_start)):
        played = session.scalars(
            select(F.id).where(F.season_id == season.id, F.status == "played")
        ).all()
        with_xg = session.scalar(
            select(func.count()).select_from(X).join(F, F.id == X.fixture_id)
            .where(F.season_id == season.id)
        )  # fmt: skip
        apps = session.execute(
            select(A.fixture_id, A.player_id)
            .join(F, F.id == A.fixture_id)
            .where(F.season_id == season.id, F.status == "played", A.minutes > 0)
        ).all()
        matched = set(
            session.execute(
                select(AX.fixture_id, AX.player_id)
                .join(F, F.id == AX.fixture_id)
                .where(F.season_id == season.id, AX.player_id.is_not(None))
            ).all()
        )
        xg_fixtures = set(
            session.scalars(
                select(X.fixture_id).join(F, F.id == X.fixture_id).where(F.season_id == season.id)
            )
        )
        in_xg = [a for a in apps if a[0] in xg_fixtures]
        out.append({
            "season": season.slug,
            "fixtures_played": len(played),
            "fixtures_xg": with_xg,
            "appearances": len(apps),
            "appearances_matched": sum(tuple(a) in matched for a in apps),
            "appearances_in_xg_fixtures": len(in_xg),
            "matched_in_xg_fixtures": sum(tuple(a) in matched for a in in_xg),
        })  # fmt: skip
    return out
