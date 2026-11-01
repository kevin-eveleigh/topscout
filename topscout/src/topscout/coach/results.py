"""Scoring a round per user (design: "Results"): what they fielded and what was
recommended, both on the shared official points.

- `points_actual` is lineup points only: the XI at 100%, the bench at 50%, the captain
  x2 (x3 in super-captain rounds). The match-of-the-week prediction is scored separately
  (`prediction_points`), as are the recommendation's (`recommended_points`,
  `recommended_prediction_points`). Bonuses are not modelled per user in v1.
- The recommendation a round is judged against is the last one before its deadline.
- A round nobody confirmed after the deadline is scored on the last provisional lineup
  and marked unconfirmed; a lineup entered by hand (`coach/lineup.py`) never is.
- Scoring is recomputed while points come in (a match played weeks late), and the round
  becomes `scored` once all its matches are played or Scorito calls it definitive.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from engine.prediction import points as prediction_points_for
from topscout.coach import teams
from topscout.coach.recommend import match_of_the_week
from topscout.core import models as m

WINDOW = timedelta(days=60)


def round_points(session: Session, rnd: m.Round) -> dict[int, int]:
    """Official points per player over the round's fixtures (a double round sums)."""
    A, F = m.Appearance, m.Fixture
    return {
        pid: int(pts)
        for pid, pts in session.execute(
            select(A.player_id, func.sum(func.coalesce(A.points_total, 0)))
            .join(F, F.id == A.fixture_id)
            .where(F.round_id == rnd.id)
            .group_by(A.player_id)
        )
    }


def counter(
    session: Session, rnd: m.Round, season_id: int, player_ids
) -> Callable[[int, str, bool], float | None]:
    """What a player counted in a lineup this round: his official points at his weight
    (the bench at 50%, the captain at the round's factor, the tribune nothing), or None
    while his club still has a match to play."""
    rules = teams.ruleset_for(session, rnd.season_id)
    factor = rules.captain_factor_for(rnd.number)
    pts = round_points(session, rnd)
    club_of = {
        p: lst.club_id
        for p, lst in teams.listings_for(session, season_id, player_ids, rnd.deadline_at).items()
    }
    fixtures = session.scalars(select(m.Fixture).where(m.Fixture.round_id == rnd.id)).all()
    pending = {
        c for f in fixtures if f.status != "played" for c in (f.home_club_id, f.away_club_id)
    }

    def counted(pid: int, role: str, captain: bool) -> float | None:
        raw = pts.get(pid)
        if raw is None and club_of.get(pid) not in pending:
            raw = 0  # his club played (or had no match) and he did not score
        return None if raw is None else float(raw * weight(rules, factor, role, captain))

    return counted


def weight(rules, factor: int, role: str, captain: bool):
    """What a player's points count for in a lineup: the bench at its weight, the captain
    at the round's factor (only in the XI), the tribune nothing."""
    if role == "tribune":
        return 0
    return rules.bench_weight if role == "bench" else factor if captain else 1


def lineup_points(
    pts: dict[int, int], xi, bench, captain: int | None, factor: int, bench_weight: Decimal
) -> Decimal:
    total = Decimal(sum(pts.get(p, 0) for p in xi))
    total += bench_weight * sum(pts.get(p, 0) for p in bench)
    if captain is not None and captain in set(xi):
        total += (factor - 1) * pts.get(captain, 0)
    return total


def prediction_score(
    pred: dict | None, fixture: m.Fixture | None, toto: int, extra: int, *, live: bool = False
) -> int | None:
    """The prediction's points on the final score; with `live`, on the score so far too
    (what it would get if the match ended now)."""
    statuses = ("played", "live") if live else ("played",)
    if not pred or fixture is None or fixture.status not in statuses or fixture.home_score is None:
        return None
    h, a = int(pred["home"]), int(pred["away"])
    actual = (fixture.home_score, fixture.away_score)

    def sign(x: int, y: int) -> int:
        return (x > y) - (x < y)

    if sign(h, a) != sign(*actual):
        return 0
    return toto + (extra if (h, a) == actual else 0)


def complete(session: Session, rnd: m.Round, now: datetime) -> bool:
    if rnd.definitive_at is not None and rnd.definitive_at <= now:
        return True
    statuses = session.scalars(select(m.Fixture.status).where(m.Fixture.round_id == rnd.id)).all()
    return bool(statuses) and all(s == "played" for s in statuses)


def score_round(session: Session, rnd: m.Round, now: datetime, team_id: int | None = None) -> int:
    """(Re)score every selection of a round whose deadline has passed (or only one team's).
    Returns how many."""
    if rnd.deadline_at is None or rnd.deadline_at > now:
        return 0
    rules = teams.ruleset_for(session, rnd.season_id)
    factor = rules.captain_factor_for(rnd.number)
    bench_weight = Decimal(rules.bench_weight.numerator) / rules.bench_weight.denominator
    toto, extra = prediction_points_for(rules)
    pts = round_points(session, rnd)
    motw = match_of_the_week(session, rnd)
    done = complete(session, rnd, now)
    q = select(m.RoundSelection).where(m.RoundSelection.round_id == rnd.id)
    if team_id is not None:
        q = q.where(m.RoundSelection.team_id == team_id)
    selections = session.scalars(q).all()
    for sel in selections:
        slots = dict(
            session.execute(
                select(m.RoundSelectionSlot.player_id, m.RoundSelectionSlot.role).where(
                    m.RoundSelectionSlot.selection_id == sel.id
                )
            ).all()
        )
        if slots:
            xi = [p for p, r in slots.items() if r == "xi"]
            bench = [p for p, r in slots.items() if r == "bench"]
            sel.points_actual = lineup_points(
                pts, xi, bench, sel.captain_player_id, factor, bench_weight
            )
        else:
            sel.points_actual = None
        sel.prediction_points = prediction_score(sel.prediction, motw, toto, extra)
        rec = (
            session.get(m.Recommendation, sel.recommendation_id) if sel.recommendation_id else None
        )
        if rec is not None and rec.status == "ok":
            sel.recommended_points = lineup_points(
                pts, rec.starters, rec.bench, rec.captain_player_id, factor, bench_weight
            )
            sel.recommended_prediction_points = prediction_score(rec.prediction, motw, toto, extra)
        # Nothing after the deadline confirmed a synced lineup: it is scored as last synced.
        # A lineup entered by hand is the user's own word, whenever it was entered.
        sel.unconfirmed = (
            sel.source == "sync" and sel.status in ("submitted", "scored") and sel.locked_at is None
        )
        if done:
            if sel.status in ("submitted", "locked"):
                sel.status = "scored"
            sel.scored_at = now
        sel.updated_at = now
    session.flush()
    return len(selections)


def score_recent(session: Session, now: datetime) -> int:
    rounds = session.scalars(
        select(m.Round).where(m.Round.deadline_at <= now, m.Round.deadline_at > now - WINDOW)
    ).all()
    return sum(score_round(session, rnd, now) for rnd in rounds)
