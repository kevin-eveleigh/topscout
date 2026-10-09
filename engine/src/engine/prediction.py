"""The match-of-the-week pick (design: Engine section). No LLM, no judgement: the score s
that maximizes the expected prediction points over the joint scoreline distribution.

Scorito pays `toto` for the right outcome and `exact` for the exact score; with
`exact_includes_toto` (2026-27: 128 in total, not 64 + 128) the expectation of calling s
is toto·P(outcome(s)) + (exact - toto)·P(s), i.e. 64·(P(outcome(s)) + P(s)).

The distribution is the outer product of two Poisson goal counts (the old
MatchupRatingService approach), from odds-implied or club-strength goal rates, with the
Dixon–Coles correction: one number rho that reweights 0-0, 1-0, 0-1 and 1-1, the scores
where independent Poisson counts are known to be off. rho is fitted on 2024-25 and passed
the backtest on 2025-26 and 2026-27 (docs/backtest.md, 2026-10-09). Ties break toward
fewer goals, then fewer home goals, so the pick is deterministic.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from engine.ruleset import Ruleset

MAX_GOALS = 10
# Fitted on 2024-25 by maximum likelihood (docs/backtest.md); 0 is plain Poisson.
DIXON_COLES_RHO = -0.03


@dataclass(frozen=True)
class Pick:
    home: int
    away: int
    expected_points: float
    p_outcome: float
    p_exact: float
    p_home_win: float
    p_draw: float
    p_away_win: float

    def as_dict(self) -> dict:
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in self.__dict__.items()}


def _poisson(lam: float) -> np.ndarray:
    g = np.arange(MAX_GOALS + 1)
    logs = -lam + g * math.log(max(lam, 1e-12)) - np.array([math.lgamma(i + 1) for i in g])
    p = np.exp(logs)
    return p / p.sum()  # the tail past MAX_GOALS is folded back in proportionally


def scorelines(home_rate: float, away_rate: float, rho: float = DIXON_COLES_RHO) -> np.ndarray:
    """P[h, a] for 0..MAX_GOALS goals each."""
    if not (0 < home_rate < 20 and 0 < away_rate < 20):
        raise ValueError(f"goal rates out of range: {home_rate}, {away_rate}")
    joint = np.outer(_poisson(home_rate), _poisson(away_rate))
    if rho:
        # Dixon & Coles (1997). Clamped so that no probability goes negative.
        rho = min(max(rho, -1 / home_rate, -1 / away_rate), 1 / (home_rate * away_rate), 1.0)
        joint[0, 0] *= 1 - home_rate * away_rate * rho
        joint[0, 1] *= 1 + home_rate * rho
        joint[1, 0] *= 1 + away_rate * rho
        joint[1, 1] *= 1 - rho
        joint /= joint.sum()
    return joint


def points(ruleset: Ruleset) -> tuple[int, int]:
    """(toto, extra for the exact score) from the ruleset."""
    rules = dict(ruleset.match_of_the_week)
    toto, exact = int(rules["toto"]), int(rules["exact"])
    return toto, (exact - toto) if rules.get("exact_includes_toto", False) else exact


def pick(
    home_rate: float, away_rate: float, ruleset: Ruleset, rho: float = DIXON_COLES_RHO
) -> Pick:
    joint = scorelines(home_rate, away_rate, rho)
    p_home = float(np.tril(joint, -1).sum())
    p_draw = float(np.trace(joint))
    p_away = float(np.triu(joint, 1).sum())
    toto, extra = points(ruleset)
    best: tuple[tuple, Pick] | None = None
    for h in range(MAX_GOALS + 1):
        for a in range(MAX_GOALS + 1):
            p_outcome = p_home if h > a else (p_draw if h == a else p_away)
            p_exact = float(joint[h, a])
            value = toto * p_outcome + extra * p_exact
            # Rounded before comparing, so float noise can't decide a tie.
            key = (round(value, 9), -(h + a), -h)
            if best is None or key > best[0]:
                best = (
                    key,
                    Pick(h, a, value, p_outcome, p_exact, p_home, p_draw, p_away),
                )
    assert best is not None
    return best[1]
