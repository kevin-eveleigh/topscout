"""Exact decision costs for the draft session: what does including or excluding a player cost?

The baseline optimum is shared, so a question needs at most ONE restricted solve:
- If the decision agrees with the baseline squad, the cost is exactly 0 (no solve).
- Otherwise cost = baseline - optimum with the player fixed the other way.

Two cheap bounds bracket every cost before the exact solve:
- The replacement patch (swap the player for the best legal same-position option,
  lineups re-picked exactly) is a feasible squad, so it gives an UPPER bound on the
  cost. It also serves as the MIP start for the restricted solve.
- The LP relaxation of the restricted problem gives a LOWER bound.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from engine.draft import DraftModel
from engine.scoring import squad_value
from engine.solution import Solution


@dataclass(frozen=True)
class DecisionCost:
    player: int
    decision: str  # "include" | "exclude"
    status: str  # "free" | "optimal" | "time_limit" | "infeasible"
    cost_units: int | None  # exact; only when status is "free" or "optimal"
    cost_range_units: tuple[float, float] | None  # on a time limit: never a point cost
    patch_cost_units: int | None  # upper bound from the replacement patch
    lp_cost_units: float | None  # lower bound from the LP relaxation
    runtime_s: float
    solution: Solution | None

    @property
    def is_exact(self) -> bool:
        return self.status in ("free", "optimal")


def replacement_patch(
    model: DraftModel,
    squad: tuple[int, ...],
    player: int,
    decision: str,
    *,
    locks: Iterable[int] = (),
    excludes: Iterable[int] = (),
):
    """Best squad reachable from `squad` by one same-position swap that honours the
    decision, the budget, the club cap, and the problem's plus any extra locks and
    excludes (a branch's earlier decisions). None if no swap is legal."""
    problem = model.problem
    pool, rules = problem.pool, problem.ruleset
    locked = problem.locks | frozenset(locks)
    excluded = problem.excludes | frozenset(excludes)
    members = set(squad)
    target = pool.player(player)
    if decision == "exclude":
        outs, ins = (
            [player],
            [
                p.id
                for p in pool.players
                if p.position == target.position
                and p.id not in members
                and p.id != player
                and p.id not in excluded
            ],
        )
    elif decision == "include":
        outs = [
            pid
            for pid in squad
            if pool.player(pid).position == target.position and pid not in locked
        ]
        ins = [player]
    else:
        raise ValueError("decision must be 'include' or 'exclude'")

    best: tuple[int, tuple[int, ...]] | None = None
    cost = sum(pool.player(p).price for p in squad)
    for out in outs:
        for inn in ins:
            trial = (members - {out}) | {inn}
            if cost - pool.player(out).price + pool.player(inn).price > problem.budget:
                continue
            if max(Counter(pool.player(p).club for p in trial).values()) > rules.max_per_club:
                continue
            units, _ = squad_value(pool, rules, trial)
            key = tuple(sorted(trial))
            if best is None or units > best[0] or (units == best[0] and key < best[1]):
                best = (units, key)
    return best


def decision_cost(
    model: DraftModel,
    baseline: Solution,
    player: int,
    decision: str,
    *,
    warm: bool = True,
    bounds: bool = True,
    time_limit: float | None = None,
) -> DecisionCost:
    if not baseline.info.is_exact:
        raise ValueError("decision costs need an exact baseline (it hit its time limit)")
    in_squad = player in baseline.squad
    if (decision == "include") == in_squad:
        return DecisionCost(player, decision, "free", 0, None, 0, 0.0, 0.0, baseline)

    patch = replacement_patch(model, baseline.squad, player, decision)
    patch_cost = baseline.units - patch[0] if patch else None
    fixed = {player: 1 if decision == "include" else 0}
    lp_cost = None
    if bounds:
        lp = model.lp_bound(fixed=fixed)
        lp_cost = None if lp is None else max(0.0, baseline.units - lp)
    start = patch[1] if (warm and patch) else None
    sol = model.solve(fixed=fixed, start=start, time_limit=time_limit)
    if sol is None:
        return DecisionCost(
            player, decision, "infeasible", None, None, patch_cost, lp_cost, 0.0, None
        )
    if sol.info.is_exact:
        return DecisionCost(
            player, decision, "optimal", baseline.units - sol.units, None,
            patch_cost, lp_cost, sol.info.runtime_s, sol,
        )  # fmt: skip
    # Time limit: the incumbent gives the upper end, the dual bound the lower end.
    dual = sol.info.dual_bound_units
    low = max(0.0, baseline.units - dual) if dual is not None else (lp_cost or 0.0)
    return DecisionCost(
        player, decision, "time_limit", None, (low, float(baseline.units - sol.units)),
        patch_cost, lp_cost, sol.info.runtime_s, sol,
    )  # fmt: skip
