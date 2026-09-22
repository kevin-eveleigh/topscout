"""The per-round lineup block every model shares.

For each round r and player p: binaries s (starter), b (bench), c (captain).
    s + b <= member[p, r]      (tribune is whatever is left of the squad)
    c <= s,  sum s = 11, sum b = 4, sum c = 1, starter formation bounds
Objective: w_s*xp*s + w_b*xp*b + w_c*xp*c, the exact integer weights from the ruleset.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from engine._mip import TIE_BREAK_MAX, Mip
from engine.pool import Pool
from engine.ruleset import POSITIONS, Ruleset


@dataclass(frozen=True)
class LineupVars:
    s: np.ndarray  # (P, R) column indices
    b: np.ndarray
    c: np.ndarray


def add_lineup_block(
    mip: Mip,
    pool: Pool,
    ruleset: Ruleset,
    member: np.ndarray | None,
    *,
    role_tie_break: bool = False,
) -> LineupVars:
    """`member` is a (P, R) array of membership columns, or None when every pool player
    is in the squad (the fixed-roster lineup model)."""
    n_p, n_r = pool.xp.shape
    positions = pool.positions()
    s = np.empty((n_p, n_r), dtype=np.int32)
    b = np.empty((n_p, n_r), dtype=np.int32)
    c = np.empty((n_p, n_r), dtype=np.int32)
    # Prefer the lower player id among equal-value roles (fixed-roster model only; the
    # draft models re-derive canonical lineups with the exact oracle instead).
    roles_chosen = (ruleset.starters + ruleset.bench + 1) * n_r
    tb = -TIE_BREAK_MAX * np.arange(1, n_p + 1) / ((n_p + 1) * roles_chosen)
    for j, r in enumerate(pool.rounds):
        w_s, w_b, w_c = ruleset.unit_weights(r)
        xp = pool.xp[:, j].astype(np.float64)
        extra = tb if role_tie_break else 0.0
        s[:, j] = mip.add_vars(n_p, cost=w_s * xp + extra)
        b[:, j] = mip.add_vars(n_p, cost=w_b * xp + extra)
        c[:, j] = mip.add_vars(n_p, cost=w_c * xp + extra)

    flat_s, flat_b, flat_c = s.ravel(), b.ravel(), c.ravel()
    if member is None:
        mip.add_rows(np.stack([flat_s, flat_b], axis=1), [1, 1], -np.inf, 1)
    else:
        mip.add_rows(np.stack([flat_s, flat_b, member.ravel()], axis=1), [1, 1, -1], -np.inf, 0)
    mip.add_rows(np.stack([flat_c, flat_s], axis=1), [1, -1], -np.inf, 0)

    ones = np.ones(n_p)
    bounds = ruleset.formation_bounds
    pos_rows = {pos: np.flatnonzero(positions == pos) for pos in POSITIONS}
    for j in range(n_r):
        mip.add_row(s[:, j], ones, ruleset.starters, ruleset.starters)
        mip.add_row(b[:, j], ones, ruleset.bench, ruleset.bench)
        mip.add_row(c[:, j], ones, 1, 1)
        for pos in POSITIONS:
            rows = pos_rows[pos]
            if len(rows):
                lo, hi = bounds[pos]
                mip.add_row(s[rows, j], np.ones(len(rows)), lo, hi)
            elif bounds[pos][0] > 0:
                raise ValueError(f"no {pos} in the pool but the formation needs one")
    return LineupVars(s=s, b=b, c=c)


def lineup_start(pool: Pool, block: LineupVars, lineups, values: np.ndarray) -> None:
    """Write canonical lineups into a MIP-start vector (in place)."""
    for j, lu in enumerate(lineups):
        for pid in lu.starters:
            values[block.s[pool.index(pid), j]] = 1
        for pid in lu.bench:
            values[block.b[pool.index(pid), j]] = 1
        values[block.c[pool.index(lu.captain), j]] = 1
