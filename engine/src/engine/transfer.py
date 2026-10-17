"""The transfer model: is a golden sub worth more than keeping its +250 bonus?

A fixed roster enters the remaining horizon. Squad membership becomes per round,
x[p, r], and changes only through at most `t_max` swaps. Each unused golden sub is
worth `unused_bonus` (250), so each swap costs exactly that in the objective. The
answer is the best plan, and its gain over keeping the roster unchanged.

in/out are continuous: x is binary, so in - out = x[r] - x[r-1] makes them integral.

`transfer_options` ranks the next-best plans too: each new solve excludes the plans
already found, so no option makes all of an earlier option's moves.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

from engine._block import add_lineup_block
from engine._mip import Mip
from engine.pool import Pool
from engine.ruleset import POSITIONS, Ruleset
from engine.scoring import squad_value
from engine.solution import SolveInfo

SWAP_TIE_BREAK = 0.1  # prefer no swap when a swap gains exactly its price


@dataclass(frozen=True)
class Swap:
    round: int
    out: int
    inn: int


@dataclass(frozen=True)
class TransferPlan:
    swaps: tuple[Swap, ...]
    plan_units: int  # lineup points of the plan, after subtracting forfeited bonuses
    keep_units: int  # lineup points of keeping the roster, no swaps
    scale: int
    info: SolveInfo

    @property
    def gain_units(self) -> int:
        return self.plan_units - self.keep_units

    @property
    def gain_points(self) -> float:
        return self.gain_units / (100 * self.scale)


def transfer(
    pool: Pool,
    ruleset: Ruleset,
    roster: Iterable[int],
    rounds: Iterable[int],
    *,
    t_max: int,
    unused_bonus: int,
    budget: int,
    unbuyable: Iterable[int] = (),
    exclude: Iterable[Iterable[Swap]] = (),
    swap_rounds: Iterable[int] | None = None,
    time_limit: float | None = None,
) -> TransferPlan:
    """Best swaps over `rounds` for `roster`. Every roster player must be in the pool;
    players who left the market belong in `unbuyable` (they can go, never come back).
    Each plan in `exclude` is ruled out: no answer makes all of its moves (its players
    out and in, whatever the rounds). `swap_rounds` limits the rounds a swap may happen
    in (None: any round of the horizon)."""
    horizon = sorted(set(rounds))
    sub = pool.restrict(horizon)
    squad = sorted(set(roster))
    n_p, n_r = sub.xp.shape
    in_roster = np.zeros(n_p)
    in_roster[[sub.index(p) for p in squad]] = 1

    mip = Mip()
    penalty = unused_bonus * 100 * ruleset.scale  # one swap's forfeited bonus, in units
    x = np.stack([mip.add_vars(n_p) for _ in range(n_r)], axis=1)
    inn = np.stack(
        [mip.add_vars(n_p, cost=-(penalty + SWAP_TIE_BREAK), integer=False) for _ in range(n_r)],
        axis=1,
    )
    out = np.stack([mip.add_vars(n_p, integer=False) for _ in range(n_r)], axis=1)

    # Flow: x[r] - x[r-1] = in[r] - out[r], with x[-1] = the roster.
    mip.add_rows(
        np.stack([x[:, 0], inn[:, 0], out[:, 0]], axis=1), [1, -1, 1], in_roster, in_roster
    )
    for j in range(1, n_r):
        cols = np.stack([x[:, j], x[:, j - 1], inn[:, j], out[:, j]], axis=1)
        mip.add_rows(cols, [1, -1, -1, 1], 0, 0)
    mip.add_row(inn.ravel(), np.ones(inn.size), -np.inf, t_max)

    positions, prices, clubs = sub.positions(), sub.prices(), sub.clubs()
    roster_cost = int(prices[in_roster > 0].sum())
    cap = max(budget, roster_cost)  # a roster already over budget may still be kept
    unit = math.gcd(cap, *map(int, prices))
    for j in range(n_r):
        mip.add_row(x[:, j], np.ones(n_p), ruleset.squad_size, ruleset.squad_size)
        for pos in POSITIONS:
            rows = np.flatnonzero(positions == pos)
            need = ruleset.positions[pos]
            mip.add_row(x[rows, j], np.ones(len(rows)), need, need)
        mip.add_row(x[:, j], prices / unit, -np.inf, cap // unit)
        for club in np.unique(clubs):
            rows = np.flatnonzero(clubs == club)
            held = int(in_roster[rows].sum())
            limit = max(ruleset.max_per_club, held)
            if len(rows) > limit:
                mip.add_row(x[rows, j], np.ones(len(rows)), -np.inf, limit)

    # A no-good cut per excluded plan, on its own players only: an answer may share all
    # but one of its moves. (Counting every other swap -1 as well would also allow
    # supersets of a smaller plan, but that dense row made the solve 6x slower.)
    for plan in exclude:
        ins = [sub.index(s.inn) for s in plan]
        outs = [sub.index(s.out) for s in plan]
        if not ins:
            continue
        mip.add_row(
            np.concatenate([inn[ins].ravel(), out[outs].ravel()]),
            np.ones((len(ins) + len(outs)) * n_r),
            -np.inf, len(ins) + len(outs) - 1,
        )  # fmt: skip

    add_lineup_block(mip, sub, ruleset, x)
    mip.build()
    blocked = [sub.index(p) for p in set(unbuyable) if p in sub]
    if blocked:
        mip.set_bounds(inn[blocked].ravel(), 0, 0)
    if swap_rounds is not None:
        allowed = set(swap_rounds)
        frozen = [j for j, r in enumerate(horizon) if r not in allowed]
        if frozen:
            mip.set_bounds(inn[:, frozen].ravel(), 0, 0)
            mip.set_bounds(out[:, frozen].ravel(), 0, 0)

    raw = mip.solve(time_limit=time_limit)
    keep_units, _ = squad_value(sub, ruleset, squad)
    info = SolveInfo(
        status=raw.status, runtime_s=raw.runtime_s, mip_gap=raw.gap,
        dual_bound_units=raw.dual_bound, nodes=raw.nodes,
    )  # fmt: skip
    if raw.values is None:
        return TransferPlan((), keep_units, keep_units, ruleset.scale, info)

    xv = np.round(raw.values[x]).astype(int)
    swaps: list[Swap] = []
    prev = in_roster.astype(int)
    plan_units = 0
    for j, r in enumerate(horizon):
        now = xv[:, j]
        gone = sorted(sub.players[i].id for i in np.flatnonzero((prev == 1) & (now == 0)))
        came = sorted(sub.players[i].id for i in np.flatnonzero((prev == 0) & (now == 1)))
        for pos in POSITIONS:
            o = [p for p in gone if sub.player(p).position == pos]
            n = [p for p in came if sub.player(p).position == pos]
            swaps.extend(Swap(r, a, b) for a, b in zip(o, n, strict=True))
        members = [sub.players[i].id for i in np.flatnonzero(now == 1)]
        units, _ = squad_value(sub, ruleset, members, [r])
        plan_units += units
        prev = now
    plan_units -= penalty * len(swaps)
    if raw.status != "optimal" and plan_units < keep_units:
        # A solve cut short can stop on a plan worse than keeping the roster, which is
        # always allowed: keep it then (unproven, as the status says).
        return TransferPlan((), keep_units, keep_units, ruleset.scale, info)
    return TransferPlan(tuple(swaps), plan_units, keep_units, ruleset.scale, info)


def score_plan(
    pool: Pool,
    ruleset: Ruleset,
    roster: Iterable[int],
    rounds: Iterable[int],
    swaps: Iterable[Swap],
    *,
    unused_bonus: int,
) -> TransferPlan:
    """A given plan scored as `transfer` scores its own: per round the best lineup of the
    squad after the swaps made by then, less one forfeited bonus per swap, against
    keeping the roster. No rules are checked here (the caller does)."""
    horizon = sorted(set(rounds))
    sub = pool.restrict(horizon)
    squad = sorted(set(roster))
    plan = tuple(swaps)
    keep_units, _ = squad_value(sub, ruleset, squad)
    members = set(squad)
    plan_units = 0
    for r in horizon:
        for s in plan:
            if s.round == r:
                members = (members - {s.out}) | {s.inn}
        units, _ = squad_value(sub, ruleset, members, [r])
        plan_units += units
    plan_units -= unused_bonus * 100 * ruleset.scale * len(plan)
    info = SolveInfo(status="optimal", runtime_s=0.0, mip_gap=0.0, dual_bound_units=None, nodes=0)
    return TransferPlan(plan, plan_units, keep_units, ruleset.scale, info)


def transfer_options(
    pool: Pool,
    ruleset: Ruleset,
    roster: Iterable[int],
    rounds: Iterable[int],
    *,
    n: int,
    next_time_limit: float | None = None,
    **kw,
) -> list[TransferPlan]:
    """Up to `n` plans, best first. The first is `transfer`'s answer (no swaps means
    keep the roster); the others follow only while they beat keeping it, the bonuses
    included. Takes `transfer`'s keyword arguments; `next_time_limit` replaces its
    `time_limit` after the first solve (each cut makes the next solve harder). A first
    solve cut short before it found a plan better than keeping is asked again."""
    roster, rounds = list(roster), list(rounds)
    first = transfer(pool, ruleset, roster, rounds, **kw)
    if not first.swaps and first.info.status == "optimal":
        return [first]  # keeping is proven best
    if next_time_limit is not None:
        kw["time_limit"] = next_time_limit
    # A keep the first solve could not prove is asked again, with the longer limit.
    found = [first] if first.swaps else []
    while len(found) < n:
        plan = transfer(pool, ruleset, roster, rounds, exclude=[p.swaps for p in found], **kw)
        if not plan.swaps or plan.gain_units <= 0:
            break
        found.append(plan)
    # Solves cut short can come back out of order.
    return sorted(found, key=lambda p: -p.gain_units) or [first]
