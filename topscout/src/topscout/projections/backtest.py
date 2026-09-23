"""The identical-fold backtest harness (T5, D3, D16).

Two jobs:

1. **Reproduce** an imported Laravel backtest run's recorded metric (its D46 gate: MAE
   ratio and top-100 Spearman on per-player totals over the folds), from its stored
   projections and today's outcomes. That proves the folds, the projections and the
   outcomes in TopScout are the ones Laravel scored.
2. **Gate** (owner, 2026-09-23): on every fold of a baseline run, solve the round draft
   (the engine's best 18 and its XI, bench and captain, under the season's ruleset, from
   the market listed at the fold's deadline) once with the baseline's xp and once with a
   v3 model's xp, and score both picks on the official points of that round: starters
   100%, bench 50%, the captain x2 (x3 in super-captain rounds). The v3 model passes
   when its total over the folds is >= the baseline's (a tie passes). The paired
   difference per fold, a bootstrap interval and the D46 metrics are reported alongside;
   they never decide.

Every scored fold is stored as `backtest_run` / `backtest_fold` (provenance `topscout`),
with each fold's picks, so a result can be audited.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import resources

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from engine.draft import round_draft
from engine.pool import Player, Pool
from engine.ruleset import Ruleset, load_ruleset
from engine.scoring import lineup_units
from topscout.core import models as m
from topscout.projections import model as v3
from topscout.projections import runs

POLICY = "identical-fold-realized-v1"
D46 = {"min_minutes": 450, "top_n": 100}


# --- outcomes and D46 -----------------------------------------------------------------------


def outcomes(session: Session, round_id: int) -> dict[int, tuple[float, int]]:
    """Official Scorito points and minutes per player in a round's fixtures. Held-out
    targets: read only after a fold's projections exist. A missing total counts 0."""
    A, F = m.Appearance, m.Fixture
    return {
        pid: (float(pts), int(mins))
        for pid, pts, mins in session.execute(
            select(A.player_id, func.sum(func.coalesce(A.points_total, 0)), func.sum(A.minutes))
            .join(F, F.id == A.fixture_id)
            .where(F.round_id == round_id)
            .group_by(A.player_id)
        )
    }


def _ranks(values: list[float]) -> list[float]:
    """Average tie ranks, highest value = rank 1 (as Laravel's BacktestMetricsService)."""
    order = sorted(range(len(values)), key=lambda i: -values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + 1 + j + 1) / 2
        i = j + 1
    return ranks


def spearman(projected: list[float], actual: list[float]) -> float | None:
    if len(projected) < 2:
        return None
    rp, ra = _ranks(projected), _ranks(actual)
    mp, ma = sum(rp) / len(rp), sum(ra) / len(ra)
    cov = sum((x - mp) * (y - ma) for x, y in zip(rp, ra, strict=True))
    den = math.sqrt(sum((x - mp) ** 2 for x in rp) * sum((y - ma) ** 2 for y in ra))
    return None if den <= 1e-9 else round(cov / den, 6)


def d46_metrics(totals: list[tuple[float, float, int]]) -> dict:
    """Laravel's D46 gate over per-player (projected, actual, minutes) totals, rounded to
    cents first as Laravel did: MAE, MAE / mean actual, and Spearman over the top 100 by
    projection, on players with at least 450 minutes in the folds."""
    rows = [(round(p, 2), round(a, 2), n) for p, a, n in totals if n >= D46["min_minutes"]]
    if not rows:
        return {"sample_size": 0, "mae": None, "mae_ratio": None, "spearman": None}
    mae = sum(abs(p - a) for p, a, _ in rows) / len(rows)
    mean = sum(a for _, a, _ in rows) / len(rows)
    top = sorted(rows, key=lambda r: -r[0])[: D46["top_n"]]
    return {
        "sample_size": len(rows),
        "mae": round(mae, 6),
        "mean_actual_points": round(mean, 6),
        "mae_ratio": round(mae / abs(mean), 6) if abs(mean) > 1e-9 else None,
        "spearman": spearman([r[0] for r in top], [r[1] for r in top]),
    }


# --- folds and scoring ----------------------------------------------------------------------


@dataclass(frozen=True)
class Fold:
    fold_id: int
    round_id: int
    round_number: int
    deadline_at: datetime
    projection_run_id: int | None


def folds_of(session: Session, backtest_run: m.BacktestRun) -> list[Fold]:
    F, R = m.BacktestFold, m.Round
    return [
        Fold(f.id, f.round_id, n, f.deadline_at, f.projection_run_id)
        for f, n in session.execute(
            select(F, R.number)
            .join(R, R.id == F.round_id)
            .where(F.backtest_run_id == backtest_run.id, F.status == "completed")
            .order_by(R.number)
        )
    ]


def xp_of(session: Session, projection_run_id: int, round_id: int) -> dict[int, float]:
    P = m.PlayerRoundProjection
    return {
        pid: float(xp)
        for pid, xp in session.execute(
            select(P.player_id, P.xp).where(
                P.projection_run_id == projection_run_id, P.round_id == round_id
            )
        )
    }


def market_at(session: Session, season_id: int, at: datetime) -> list[Player]:
    """The engine's pool as listed at a moment (one listing per player: the latest)."""
    L = m.MarketListing
    latest: dict[int, Player] = {}
    for pid, pos, club, price in session.execute(
        select(L.player_id, L.position, L.club_id, L.price)
        .where(
            L.season_id == season_id,
            L.valid_from <= at,
            (L.valid_to.is_(None)) | (L.valid_to > at),
        )
        .order_by(L.player_id, L.valid_from, L.id)
    ):
        latest[pid] = Player(id=pid, position=pos, club=club, price=price)
    return [latest[p] for p in sorted(latest)]


def score_fold(
    players: list[Player],
    ruleset: Ruleset,
    round_no: int,
    xp: dict[int, float],
    actual: dict[int, tuple[float, int]],
) -> dict:
    """Solve the round draft on `xp`, score its lineup on actual points."""
    pool = Pool.build(players, [round_no], {(p.id, round_no): xp.get(p.id, 0.0) for p in players})
    sol = round_draft(pool, ruleset, round_no)
    if sol is None or not sol.info.is_exact:
        raise RuntimeError(f"round {round_no}: the draft solve was not optimal")
    lineup = sol.lineups[0]
    real = Pool.build(
        players,
        [round_no],
        {(p.id, round_no): actual.get(p.id, (0.0, 0))[0] for p in players},
    )
    return {
        "realized": lineup_units(real, ruleset, lineup) / (100 * ruleset.scale),
        "projected": sol.points,
        "squad": list(sol.squad),
        "starters": list(lineup.starters),
        "bench": list(lineup.bench),
        "captain": lineup.captain,
    }


def hindsight(
    players: list[Player], ruleset: Ruleset, round_no: int, actual: dict[int, tuple[float, int]]
) -> float:
    """The best any squad could have scored: the ceiling a fold's picks are measured against."""
    pool = Pool.build(
        players, [round_no], {(p.id, round_no): actual.get(p.id, (0.0, 0))[0] for p in players}
    )
    return round_draft(pool, ruleset, round_no).points


def bootstrap(diffs: list[float], *, n: int = 4000, seed: int = 20260923) -> dict:
    """A paired bootstrap over folds of the total difference: 5th and 95th percentiles,
    and how often the total is >= 0. Informational only; fixed seed, so reproducible."""
    d = np.array(diffs)
    rng = np.random.default_rng(seed)
    totals = d[rng.integers(0, len(d), size=(n, len(d)))].sum(axis=1)
    return {
        "p05": round(float(np.percentile(totals, 5)), 1),
        "p95": round(float(np.percentile(totals, 95)), 1),
        "share_ge_0": round(float(np.mean(totals >= 0)), 4),
    }


# --- 1. reproduce a legacy run --------------------------------------------------------------


def laravel_points(session: Session) -> dict[int, float]:
    """Appearance id -> the points Laravel computed for the 15 appearances Scorito never
    scored (`topscout/legacy/laravel_points.json`, keyed on Scorito's match and player)."""
    data = json.loads(
        resources.files("topscout.legacy").joinpath("laravel_points.json").read_text()
    )
    A, F, P = m.Appearance, m.Fixture, m.Player
    out = {}
    for row in data["appearances"]:
        aid = session.scalar(
            select(A.id)
            .join(F, F.id == A.fixture_id)
            .join(P, P.id == A.player_id)
            .where(
                F.scorito_match_id == row["scorito_match_id"],
                P.scorito_player_id == row["scorito_player_id"],
            )
        )
        if aid is not None:
            out[aid] = float(row["laravel_points"])
    return out


def reproduce(session: Session, legacy_run: m.BacktestRun) -> dict:
    """Laravel's D46 metrics recomputed from the run's stored projections.

    Outcomes are official Scorito points, except for the 15 appearances Scorito never
    scored, where Laravel used points it computed itself (`laravel_points`): the
    reproduction uses those too, so it matches the recorded metric exactly.
    """
    overrides = laravel_points(session)
    totals: dict[int, list[float]] = {}
    extra: dict[tuple[int, int], float] = defaultdict(float)
    if overrides:
        A, F = m.Appearance, m.Fixture
        for aid, rid, pid in session.execute(
            select(A.id, F.round_id, A.player_id)
            .join(F, F.id == A.fixture_id)
            .where(A.id.in_(list(overrides)), A.points_total.is_(None))
        ):
            extra[(rid, pid)] += overrides[aid]
    for fold in folds_of(session, legacy_run):
        xp = xp_of(session, fold.projection_run_id, fold.round_id)
        actual = outcomes(session, fold.round_id)
        for pid in sorted(xp):
            pts, mins = actual.get(pid, (0.0, 0))
            t = totals.setdefault(pid, [0.0, 0.0, 0])
            t[0] += xp[pid]
            t[1] += pts + extra.get((fold.round_id, pid), 0.0)
            t[2] += mins
    mine = d46_metrics([tuple(t) for t in totals.values()])
    recorded = (legacy_run.metrics or {}).get("gate", {})
    return {
        "legacy_backtest_run": legacy_run.legacy_id,
        "folds": len(folds_of(session, legacy_run)),
        "recomputed": mine,
        "recorded": {k: recorded.get(k) for k in ("sample_size", "mae", "mae_ratio", "spearman")},
        "delta": {
            k: None
            if mine.get(k) is None or recorded.get(k) is None
            else round(mine[k] - recorded[k], 6)
            for k in ("sample_size", "mae", "mae_ratio", "spearman")
        },
    }


# --- 2. score and gate ----------------------------------------------------------------------


def _season(session: Session, season_id: int) -> m.Season:
    return session.get(m.Season, season_id)


def rescore_legacy(session: Session, legacy_run: m.BacktestRun) -> m.BacktestRun:
    """Score a legacy run's own projections with the realized-points metric, and store it."""
    season = _season(session, legacy_run.season_id)
    ruleset = load_ruleset(season.slug)
    return _score(
        session,
        season,
        ruleset,
        folds_of(session, legacy_run),
        lambda fold: (
            fold.projection_run_id,
            xp_of(session, fold.projection_run_id, fold.round_id),
        ),
        params={
            "kind": "rescore",
            "model": "legacy-laravel",
            "source_backtest_run_id": legacy_run.id,
            "legacy_backtest_run": legacy_run.legacy_id,
        },
        reproduction=reproduce(session, legacy_run),
    )


def latest_rescore(session: Session, legacy_run: m.BacktestRun) -> m.BacktestRun:
    """The stored re-score of a legacy run under the current ruleset, else a new one."""
    ruleset = load_ruleset(_season(session, legacy_run.season_id).slug)
    B = m.BacktestRun
    found = session.scalars(
        select(B)
        .where(
            B.provenance == "topscout",
            B.params["kind"].astext == "rescore",
            B.params["source_backtest_run_id"].as_integer() == legacy_run.id,
            B.params["ruleset"]["hash"].astext == ruleset.content_hash,
        )
        .order_by(B.id.desc())
    ).first()
    return found or rescore_legacy(session, legacy_run)


def gate(
    session: Session,
    legacy_run: m.BacktestRun,
    params: v3.Params | None = None,
    *,
    baseline: m.BacktestRun | None = None,
) -> m.BacktestRun:
    """Build a v3 projection run per fold of `legacy_run` (as of the fold's deadline),
    score it on the identical folds, and compare with the re-scored baseline."""
    params = params or v3.Params()
    season = _season(session, legacy_run.season_id)
    ruleset = load_ruleset(season.slug)
    baseline = baseline or rescore_legacy(session, legacy_run)

    def build(fold: Fold) -> tuple[int, dict[int, float]]:
        run = runs.build(
            session,
            season,
            fold.deadline_at,
            (fold.round_number,),
            params,
            purpose="backtest",
            extra={"backtest_fold_of": legacy_run.id},
        )
        return run.id, xp_of(session, run.id, fold.round_id)

    result = _score(
        session,
        season,
        ruleset,
        folds_of(session, legacy_run),
        build,
        params={
            "kind": "gate",
            "model": v3.MODEL,
            "variant": params.variant,
            "model_params": params.as_dict(),
            "baseline_backtest_run_id": baseline.id,
            "legacy_backtest_run": legacy_run.legacy_id,
        },
    )
    mine = result.metrics["realized_total"]
    theirs = baseline.metrics["realized_total"]

    def realized(run: m.BacktestRun) -> dict[int, float]:
        F = m.BacktestFold
        return {
            f.round_id: f.metrics["realized"]
            for f in session.scalars(select(F).where(F.backtest_run_id == run.id))
        }

    ours, theirs_by_round = realized(result), realized(baseline)
    diffs = [ours[r] - theirs_by_round[r] for r in sorted(ours)]
    result.metrics = {
        **result.metrics,
        "gate": {
            "criterion": "sum of realized points of the round-draft picks over identical folds",
            "v3": mine,
            "baseline": theirs,
            "difference": round(mine - theirs, 1),
            "difference_pct": round(100 * (mine - theirs) / theirs, 2),
            "folds_won": sum(d > 0 for d in diffs),
            "folds_lost": sum(d < 0 for d in diffs),
            "bootstrap": bootstrap(diffs),
        },
    }
    result.passed = mine >= theirs
    session.flush()
    return result


def _score(session, season, ruleset, folds, source, *, params, reproduction=None):
    run = m.BacktestRun(
        season_id=season.id,
        policy_version=POLICY,
        params={**params, "ruleset": {"season": ruleset.season, "version": ruleset.version,
                                      "hash": ruleset.content_hash}},
        provenance="topscout",
    )  # fmt: skip
    session.add(run)
    session.flush()
    totals: dict[int, list[float]] = {}
    realized = oracle = 0.0
    for fold in folds:
        projection_run_id, xp = source(fold)
        players = market_at(session, season.id, fold.deadline_at)
        actual = outcomes(session, fold.round_id)  # after the projections exist
        scored = score_fold(players, ruleset, fold.round_number, xp, actual)
        best = hindsight(players, ruleset, fold.round_number, actual)
        realized += scored["realized"]
        oracle += best
        for pid in sorted(xp):
            pts, mins = actual.get(pid, (0.0, 0))
            t = totals.setdefault(pid, [0.0, 0.0, 0])
            t[0] += xp[pid]
            t[1] += pts
            t[2] += mins
        session.add(
            m.BacktestFold(
                backtest_run_id=run.id,
                round_id=fold.round_id,
                projection_run_id=projection_run_id,
                deadline_at=fold.deadline_at,
                status="completed",
                coverage={"pool": len(players), "projected": len(xp)},
                metrics={**scored, "hindsight": best},
            )
        )
    run.metrics = {
        "realized_total": round(realized, 1),
        "hindsight_total": round(oracle, 1),
        "share_of_hindsight": round(realized / oracle, 4) if oracle else None,
        "folds": len(folds),
        "d46": d46_metrics([tuple(t) for t in totals.values()]),
        **({"reproduction": reproduction} if reproduction else {}),
    }
    run.completed_at = datetime.now(UTC)
    session.flush()
    return run
