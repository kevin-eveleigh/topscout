"""The weekly lineup model: a fixed 18 -> XI, bench, tribune and captain for one round."""

from __future__ import annotations

from collections.abc import Iterable

import numpy as np

from engine._block import add_lineup_block
from engine._mip import Mip
from engine.pool import Pool
from engine.ruleset import Ruleset
from engine.scoring import lineup_units
from engine.solution import RoundLineup, SolveInfo


def lineup(
    pool: Pool,
    ruleset: Ruleset,
    squad: Iterable[int],
    round_no: int,
    *,
    time_limit: float | None = None,
) -> tuple[RoundLineup | None, SolveInfo]:
    """Best lineup for a fixed squad. None when no legal lineup exists (e.g. no GK)."""
    ids = sorted(set(squad))
    sub = pool.subset(ids).restrict([round_no])
    mip = Mip()
    block = add_lineup_block(mip, sub, ruleset, member=None, role_tie_break=True)
    mip.build()
    raw = mip.solve(time_limit=time_limit)
    info = SolveInfo(status=raw.status, runtime_s=raw.runtime_s, mip_gap=raw.gap, nodes=raw.nodes)
    if raw.values is None:
        return None, info
    v = raw.values
    pick = lambda cols: tuple(sorted(sub.players[i].id for i in np.flatnonzero(v[cols] > 0.5)))  # noqa: E731
    starters, bench = pick(block.s[:, 0]), pick(block.b[:, 0])
    captain = pick(block.c[:, 0])[0]
    tribune = tuple(p for p in ids if p not in starters and p not in bench)
    result = RoundLineup(
        round=round_no, starters=starters, bench=bench, tribune=tribune, captain=captain, units=0
    )
    units = lineup_units(sub, ruleset, result)
    return RoundLineup(**{**result.__dict__, "units": units}), info
