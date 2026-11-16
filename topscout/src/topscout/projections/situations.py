"""Idea 7 (slice 6; owner, 2026-09-26): fitted situation factors on v1's start and sub
chances, instead of another hand-made rule.

For every market player whose club plays once in a round, v1 is projected as of the
round's deadline; its start chance (as log-odds) and his situation terms
(`model.situation`: absences, the match back, last role, position, price, few matches)
explain whether he started, by a ridge-penalized logistic regression. The sub chance is
fitted the same way on "came on, given he didn't start". The fit is written to
`topscout/projections/calibration/<name>.json` and read by `Params(calibration=...)`.

Pre-registered in docs/backtest.md: fitted on 2024-25 rounds 6-34, judged on 2025-26.
Deterministic: fixed Newton iterations, sorted terms.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.projections import model as v3
from topscout.projections.asof import build_inputs
from topscout.projections.devmetrics import roles
from topscout.projections.explanation import Explanation, logit

RIDGE = 1.0


def samples(session: Session, season: m.Season, rounds: range) -> list[tuple]:
    """(logit p_start, logit q_sub, terms, started, came on) per player-round."""
    out = []
    for rnd in session.scalars(
        select(m.Round)
        .where(m.Round.season_id == season.id, m.Round.number.in_(list(rounds)))
        .order_by(m.Round.number)
    ):
        inputs = build_inputs(session, season, rnd.deadline_at, (rnd.number,))
        role = roles(session, rnd.id)
        if not role:
            continue
        for p in v3.project(inputs):
            explanation = Explanation.of(p.components)
            if explanation.single is None:
                continue
            basis = explanation.basis
            ps, pb = basis.p_start, basis.p_sub
            q = pb / (1 - ps) if ps < 1 else 0.0
            what = role.get(p.player_id)
            out.append(
                (logit(ps), logit(q), list(basis.situation), what == "started", what == "sub")
            )
    return out


def _fit(x_logit: list[float], terms: list[list[str]], y: list[bool], names: list[str]) -> dict:
    """Logistic regression: intercept + slope on v1's log-odds (unpenalized) + one
    coefficient per term (ridge)."""
    idx = {t: i for i, t in enumerate(names)}
    X = np.zeros((len(y), 2 + len(names)))
    X[:, 0] = 1.0
    X[:, 1] = x_logit
    for r, ts in enumerate(terms):
        for t in ts:
            X[r, 2 + idx[t]] = 1.0
    yv = np.array(y, dtype=float)
    penalty = np.full(X.shape[1], RIDGE)
    penalty[:2] = 1e-6
    beta = np.zeros(X.shape[1])
    beta[1] = 1.0
    for _ in range(50):
        mu = 1 / (1 + np.exp(-(X @ beta)))
        grad = X.T @ (yv - mu) - penalty * beta
        hess = (X * (mu * (1 - mu))[:, None]).T @ X + np.diag(penalty)
        step = np.linalg.solve(hess, grad)
        beta = beta + step
        if float(np.max(np.abs(step))) < 1e-10:
            break
    return {
        "intercept": round(float(beta[0]), 5),
        "logit": round(float(beta[1]), 5),
        "terms": {t: round(float(beta[2 + i]), 5) for t, i in idx.items()},
        "n": len(y),
    }


def fit(session: Session, season: m.Season, rounds: range) -> dict:
    rows = samples(session, season, rounds)
    names = sorted({t for r in rows for t in r[2]})
    start = _fit([r[0] for r in rows], [r[2] for r in rows], [r[3] for r in rows], names)
    benched = [r for r in rows if not r[3]]
    sub = _fit([r[1] for r in benched], [r[2] for r in benched], [r[4] for r in benched], names)
    return {
        "fitted_on": {"season": season.slug, "rounds": [rounds.start, rounds.stop - 1]},
        "fitted_at": datetime.now(UTC).date().isoformat(),
        "ridge": RIDGE,
        "start": start,
        "sub": sub,
    }


def odds_factors(fit_: dict) -> dict[str, float]:
    """Each term as a multiplier on the odds of starting, for reading the fit."""
    return {t: round(math.exp(c), 2) for t, c in sorted(fit_["start"]["terms"].items())}
