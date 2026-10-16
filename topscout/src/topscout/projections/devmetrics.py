"""Low-noise development metrics for model changes (slice 6; owner, 2026-09-25).

The gate (29 squads, noise band about ±5%) can't tell small model changes apart. A v2
idea must first win on these, measured on the gate's own folds and fixed before any
idea is tried:

- **Start log loss** (deciding): for every market player whose club plays once in the
  round, -log of the probability the model gave to what happened: he started (with
  minutes) or he didn't. Lower is better. About 9,000 player-rounds over the 29 folds.
- **Top-60 mean** (deciding): the mean official points of the 60 highest-xp players per
  round, the metric slice 4 tuned v1 on. Higher is better.
- **Role log loss** (reported): the same over three outcomes, started, came on, didn't
  play, with p_start, p_sub and the rest.
- **Calibration** (reported): predicted against actual start rate per p_start band.
- **Returning players** (reported, idea 5): players whose last two or more club matches
  before the deadline were squad absences (no appearance, not even as an unused sub),
  after being in the squad earlier that season. Their start log loss and predicted
  against actual start rate, for all of them and for those back in the squad that round.
- **Range coverage** (reported): how often a player's points fell below, inside and above
  the "meestal tussen X en Y" range the web app shows (`coach.explain.outcome_range`);
  a true 10–90% range holds 80% with 10% on either side.

A played match where a side has nobody with minutes yet is left out of the start and role
scores (`left_out` counts them), as the model leaves it out of who plays: Scorito fills the
minutes in when it processes a match, sometimes a day or more later (round 8, 2026-10:
FEY-AZ, AJA-NEC and TEL-ADO), and until then every starter reads as unused. Never the case in
2024-25 or 2025-26, so no fold's numbers move.

Nothing is stored: each fold's inputs are cut at its deadline by the as-of layer and
projected in memory, so a comparison of variants costs a few minutes and no runs.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.coach.explain import outcome_range
from topscout.core import models as m
from topscout.projections import live
from topscout.projections import model as v3
from topscout.projections.asof import build_inputs
from topscout.projections.backtest import Fold, outcomes

TOP_N = 60
EPS = 1e-3
BANDS = (0.0, 0.1, 0.3, 0.5, 0.7, 0.9, 1.0001)


@dataclass
class Metrics:
    start_ll: float = 0.0
    role_ll: float = 0.0
    n: int = 0
    left_out: int = 0
    top: list[float] = field(default_factory=list)
    bands: dict[int, list[float]] = field(default_factory=lambda: defaultdict(lambda: [0, 0.0, 0]))
    # below, inside, above; for everyone and for likely starters (p_start >= 0.5)
    range_hits: list[int] = field(default_factory=lambda: [0, 0, 0])
    range_regulars: list[int] = field(default_factory=lambda: [0, 0, 0])
    # n, log loss, sum p_start, starts: flagged returners, and those back in the squad
    returning: dict[str, list[float]] = field(
        default_factory=lambda: {"all": [0, 0.0, 0.0, 0], "back": [0, 0.0, 0.0, 0]}
    )

    def summary(self) -> dict:
        return {
            "start_log_loss": round(self.start_ll / self.n, 5) if self.n else None,
            "role_log_loss": round(self.role_ll / self.n, 5) if self.n else None,
            "player_rounds": self.n,
            "left_out": self.left_out,
            "top60_mean": round(sum(self.top) / len(self.top), 3) if self.top else None,
            "returning": {
                k: {"n": v[0], "start_log_loss": round(v[1] / v[0], 4),
                    "predicted": round(v[2] / v[0], 3), "actual": round(v[3] / v[0], 3)}
                for k, v in self.returning.items() if v[0]
            },
            "range_coverage": _coverage(self.range_hits),
            "range_coverage_regulars": _coverage(self.range_regulars),
            "calibration": [
                {"band": f"{BANDS[i]:.1f}-{min(BANDS[i + 1], 1):.1f}", "n": b[0],
                 "predicted": round(b[1] / b[0], 3), "actual": round(b[2] / b[0], 3)}
                for i, b in sorted(self.bands.items()) if b[0]
            ],
        }  # fmt: skip


def _coverage(hits: list[int]) -> dict | None:
    n = sum(hits)
    return (
        {k: round(h / n, 3) for k, h in zip(("below", "inside", "above"), hits, strict=True)}
        if n
        else None
    )


def squad_absences(inputs) -> dict[int, int]:
    """Per player: how many of his club's most recent played matches this season in a
    row he wasn't in the matchday squad for, when he was in it earlier this season."""
    in_squad: dict[int, set[int]] = defaultdict(set)
    for a in inputs.appearances:
        if a.season_id == inputs.season_id:
            in_squad[a.player_id].add(a.fixture_id)
    by_club: dict[int, list] = defaultdict(list)
    for f in sorted(inputs.fixtures, key=lambda f: (f.kickoff_at, f.id), reverse=True):
        if f.played and f.season_id == inputs.season_id:
            by_club[f.home_club_id].append(f.id)
            by_club[f.away_club_id].append(f.id)
    out = {}
    for listing in inputs.listings:
        mine = in_squad.get(listing.player_id)
        if not mine:
            continue
        streak = 0
        for fid in by_club.get(listing.club_id, []):
            if fid in mine:
                break
            streak += 1
        if streak and any(fid in mine for fid in by_club.get(listing.club_id, [])):
            out[listing.player_id] = streak
    return out


def in_squad(session: Session, round_id: int) -> set[int]:
    """Players with any appearance in the round, an unused sub included."""
    A, F = m.Appearance, m.Fixture
    return set(
        session.scalars(
            select(A.player_id).join(F, F.id == A.fixture_id).where(F.round_id == round_id)
        )
    )


def roles(session: Session, round_id: int) -> dict[int, str]:
    """started | sub per player with minutes in the round's fixtures."""
    A, F = m.Appearance, m.Fixture
    out: dict[int, str] = {}
    for pid, started in session.execute(
        select(A.player_id, A.started)
        .join(F, F.id == A.fixture_id)
        .where(F.round_id == round_id, A.minutes > 0)
    ):
        out[pid] = "started" if started or out.get(pid) == "started" else "sub"
    return out


def without_minutes(session: Session, round_id: int) -> set[int]:
    """The round's played matches where a side has nobody with minutes yet."""
    A, F = m.Appearance, m.Fixture
    played = session.execute(
        select(F.id, F.home_club_id, F.away_club_id).where(
            F.round_id == round_id, F.status == "played"
        )
    ).all()
    with_minutes = set(
        session.execute(
            select(A.fixture_id, A.club_id)
            .where(A.fixture_id.in_([f for f, _, _ in played]), A.minutes > 0)
            .distinct()
        ).all()
    )
    return {f for f, home, away in played if not {(f, home), (f, away)} <= with_minutes}


def score(session: Session, season: m.Season, folds: list[Fold], params: v3.Params) -> dict:
    metrics = Metrics()
    for fold in folds:
        inputs = build_inputs(session, season, fold.deadline_at, (fold.round_number,))
        projections = v3.project(inputs, params)
        _add(metrics, session, fold.round_id, projections, squad_absences(inputs))
    return metrics.summary()


def score_live(session: Session, season_id: int) -> list[dict]:
    """Each closed round with a shadow: the live run and the shadow candidate that stood at
    its deadline, scored alike (`live.shadows`)."""
    P = m.PlayerRoundProjection
    out = []
    for rnd, live_id, shadow_id in live.shadows(session, season_id):
        if not roles(session, rnd.id):
            continue  # not played yet, or its appearances aren't in
        row = {"round": rnd.number, "live_run": live_id, "shadow_run": shadow_id}
        for key, run_id in (("live", live_id), ("shadow", shadow_id)):
            rows = session.scalars(
                select(P).where(P.projection_run_id == run_id, P.round_id == rnd.id)
            ).all()
            metrics = Metrics()
            _add(metrics, session, rnd.id, rows, {})
            row[key] = metrics.summary()
        out.append(row)
    return out


def _add(metrics: Metrics, session: Session, round_id: int, projections, absent: dict) -> None:
    """Score one round's projections (model output or stored rows) on what happened."""
    actual = outcomes(session, round_id)  # after the projections exist
    role = roles(session, round_id)
    back = in_squad(session, round_id)
    pending = without_minutes(session, round_id)
    top = sorted(projections, key=lambda p: (-float(p.xp), p.player_id))[:TOP_N]
    metrics.top.append(sum(actual.get(p.player_id, (0.0, 0))[0] for p in top) / len(top))
    for p in projections:
        fixtures = p.components["fixtures"]
        if len(fixtures) != 1:
            continue  # blank or double round: no single start chance to score
        if fixtures[0].get("fixture") in pending:
            metrics.left_out += 1
            continue
        ps, pb = fixtures[0]["p_start"], fixtures[0]["p_sub"]
        what = role.get(p.player_id, "none")
        started = what == "started"
        q = min(1 - EPS, max(EPS, ps))
        metrics.start_ll -= math.log(q if started else 1 - q)
        p_role = {"started": ps, "sub": pb, "none": 1 - ps - pb}[what]
        metrics.role_ll -= math.log(max(EPS, p_role))
        metrics.n += 1
        if absent.get(p.player_id, 0) >= 2:
            loss = -math.log(q if started else 1 - q)
            for key in ("all", "back") if p.player_id in back else ("all",):
                r = metrics.returning[key]
                r[0] += 1
                r[1] += loss
                r[2] += ps
                r[3] += started
        band = next(i for i in range(len(BANDS) - 1) if ps < BANDS[i + 1])
        b = metrics.bands[band]
        b[0] += 1
        b[1] += ps
        b[2] += started
        per_sub, mult = p.components.get("per_sub"), fixtures[0]["mult"]
        if per_sub is not None:
            pts_sub = sum(r * x for r, x in zip(per_sub[:4], mult, strict=True)) + per_sub[4]
            lo, hi = outcome_range(ps, pb, fixtures[0]["pts_start"], pts_sub)
            pts = actual.get(p.player_id, (0.0, 0))[0]
            where = 0 if pts < lo else (2 if pts > hi else 1)
            metrics.range_hits[where] += 1
            if ps >= 0.5:
                metrics.range_regulars[where] += 1
