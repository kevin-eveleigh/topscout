"""Round-mode and phase-mode squad drafts: one model, different horizons.

Round draft: one round, squad free. Phase draft: the locked horizon (about 13 rounds),
squad fixed across it, and each round's best XI, bench and captain re-picked inside
the solve. The phase draft assumes no transfers.

`DraftModel` is built once and reused (D11): decisions apply as bound changes, and
alternatives add no-good cuts. Every solve cross-checks the solver's objective
against the exact oracle and returns canonical lineups from it.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

import numpy as np

from engine._block import add_lineup_block, lineup_start
from engine._mip import TIE_BREAK_MAX, Mip
from engine.pool import Pool
from engine.ruleset import POSITIONS, Ruleset
from engine.scoring import squad_value
from engine.solution import Solution, SolveInfo


class ModelError(RuntimeError):
    """The MILP and the exact oracle disagree: a model bug, never a data problem."""


@dataclass(frozen=True)
class DraftProblem:
    pool: Pool
    ruleset: Ruleset
    budget: int
    locks: frozenset[int] = frozenset()
    excludes: frozenset[int] = frozenset()
    # Players already in the user's squad: among equal squads they are kept (W4).
    # Ids outside the pool are ignored; empty means today's id-only tie-break.
    owned: frozenset[int] = frozenset()

    def __post_init__(self) -> None:
        unknown = [p for p in (*self.locks, *self.excludes) if p not in self.pool]
        if unknown:
            raise ValueError(f"locks/excludes not in the pool: {sorted(unknown)}")
        if self.locks & self.excludes:
            raise ValueError(f"both locked and excluded: {sorted(self.locks & self.excludes)}")


@dataclass
class _Cut:
    players: frozenset[int]
    max_kept: int


@dataclass
class DraftModel:
    problem: DraftProblem
    tie_break: bool = True
    mip: Mip = field(init=False)
    x: np.ndarray = field(init=False)
    cuts: list[_Cut] = field(init=False, default_factory=list)
    last_status: str | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        pool, rules = self.problem.pool, self.problem.ruleset
        n_p = len(pool.players)
        self.mip = mip = Mip()
        # Among equal squads prefer owned players, then lower ids; the total stays under
        # TIE_BREAK_MAX. With nothing owned the rank is the id order, as before.
        owned = self.problem.owned
        order = sorted(range(n_p), key=lambda i: (pool.players[i].id not in owned, i))
        rank = np.empty(n_p, dtype=np.int64)
        rank[order] = np.arange(1, n_p + 1)
        self._rank = {pool.players[i].id: int(rank[i]) for i in range(n_p)}
        tb = -TIE_BREAK_MAX * rank / ((n_p + 1) * rules.squad_size) if self.tie_break else 0.0
        self._x_cost = np.broadcast_to(np.asarray(tb, dtype=np.float64), (n_p,))
        self.x = x = mip.add_vars(n_p, cost=tb)

        positions, prices, clubs = pool.positions(), pool.prices(), pool.clubs()
        mip.add_row(x, np.ones(n_p), rules.squad_size, rules.squad_size)
        for pos in POSITIONS:
            rows = np.flatnonzero(positions == pos)
            need = rules.positions[pos]
            mip.add_row(x[rows], np.ones(len(rows)), need, need)
        unit = math.gcd(self.problem.budget, *map(int, prices))  # small, exact coefficients
        mip.add_row(x, prices / unit, -np.inf, self.problem.budget // unit)
        for club in np.unique(clubs):
            rows = np.flatnonzero(clubs == club)
            if len(rows) > rules.max_per_club:
                mip.add_row(x[rows], np.ones(len(rows)), -np.inf, rules.max_per_club)

        member = np.repeat(x[:, None], len(pool.rounds), axis=1)
        self.block = add_lineup_block(mip, pool, rules, member)
        mip.build()
        self._fix(self.problem.locks, 1)
        self._fix(self.problem.excludes, 0)

    # --- decisions and cuts --------------------------------------------------

    def _fix(self, player_ids: Iterable[int], value: int) -> None:
        ids = list(player_ids)
        if ids:
            cols = self.x[[self.problem.pool.index(p) for p in ids]]
            self.mip.set_bounds(cols, value, value)

    def _release(self, player_ids: Iterable[int]) -> None:
        for pid in player_ids:
            lb = 1 if pid in self.problem.locks else 0
            ub = 0 if pid in self.problem.excludes else 1
            self.mip.set_bounds(self.x[self.problem.pool.index(pid)], lb, ub)

    def add_cut(self, players: Iterable[int], min_diff: int) -> None:
        """No-good cut: at most |players| - min_diff of these may be picked again."""
        ids = frozenset(players)
        keep = len(ids) - min_diff
        if keep < 0:
            raise ValueError("a cut cannot demand more changes than it has players")
        cols = self.x[[self.problem.pool.index(p) for p in sorted(ids)]]
        self.mip.add_row(cols, np.ones(len(cols)), -np.inf, keep)
        self.cuts.append(_Cut(ids, keep))

    # --- solving -------------------------------------------------------------

    def start_vector(self, squad: Iterable[int]) -> np.ndarray:
        pool, rules = self.problem.pool, self.problem.ruleset
        ids = sorted(set(squad))
        values = np.zeros(self.mip.n)
        values[self.x[[pool.index(p) for p in ids]]] = 1
        _, lineups = squad_value(pool, rules, ids)
        lineup_start(pool, self.block, lineups, values)
        return values

    def solve(
        self,
        *,
        fixed: Mapping[int, int] | None = None,
        start: Iterable[int] | None = None,
        time_limit: float | None = None,
    ) -> Solution | None:
        """Solve, optionally with temporary fixes {player: 0|1} and a MIP-start squad.

        Returns None when the problem is infeasible.
        """
        fixed = dict(fixed or {})
        for value in (0, 1):
            self._fix([p for p, v in fixed.items() if v == value], value)
        try:
            vector = self.start_vector(start) if start is not None else None
            raw = self.mip.solve(time_limit=time_limit, start=vector)
        finally:
            self._release(fixed)
        self.last_status = raw.status
        if raw.values is None:
            return None
        pool, rules = self.problem.pool, self.problem.ruleset
        x_val = raw.values[self.x]
        squad = [pool.players[i].id for i in np.flatnonzero(x_val > 0.5)]
        tb_value = float(np.dot(self._x_cost, np.round(x_val)))
        main = raw.objective - tb_value
        units, _ = squad_value(pool, rules, squad)
        if raw.status == "optimal" and abs(main - units) > 0.5:
            raise ModelError(f"solver main objective {main} != oracle {units} for {squad}")
        locks = set(self.problem.locks) | {p for p, v in fixed.items() if v == 1}
        excludes = set(self.problem.excludes) | {p for p, v in fixed.items() if v == 0}
        squad = self._canonical(squad, locks, excludes)
        units, lineups = squad_value(pool, rules, squad)
        return Solution(
            squad=tuple(squad),
            lineups=lineups,
            units=units,
            scale=rules.scale,
            ruleset_version=rules.version,
            ruleset_hash=rules.content_hash,
            info=SolveInfo(
                status=raw.status,
                runtime_s=raw.runtime_s,
                mip_gap=raw.gap,
                dual_bound_units=raw.dual_bound,
                nodes=raw.nodes,
                warm_start=start is not None,
            ),
        )

    def lp_bound(self, *, fixed: Mapping[int, int] | None = None) -> float | None:
        """Upper bound on the optimum (in units) from the LP relaxation."""
        fixed = dict(fixed or {})
        for value in (0, 1):
            self._fix([p for p, v in fixed.items() if v == value], value)
        try:
            bound = self.mip.lp_bound()
        finally:
            self._release(fixed)
        # The tie-break term is <= 0, so the LP value plus its maximum bounds the main part.
        return None if bound is None else bound + TIE_BREAK_MAX

    def _canonical(self, squad: list[int], locks: set[int], excludes: set[int]) -> list[int]:
        """Swap chosen players for twins that rank higher in the tie-break order (owned
        first, then lower id), twins having the same position, price and xp in every
        round, when the club cap and every cut still hold. The value cannot change."""
        pool, rules = self.problem.pool, self.problem.ruleset
        groups: dict[tuple, list[int]] = {}
        for i, p in enumerate(pool.players):
            groups.setdefault((p.position, p.price, pool.xp[i].tobytes()), []).append(p.id)
        rank = self._rank
        chosen = set(squad)
        changed = True
        while changed:
            changed = False
            for members in groups.values():
                if len(members) < 2:
                    continue
                for out in sorted((m for m in members if m in chosen), key=rank.get, reverse=True):
                    if out in locks:
                        continue
                    for inn in sorted((m for m in members if m not in chosen), key=rank.get):
                        if rank[inn] > rank[out] or inn in excludes:
                            continue
                        trial = (chosen - {out}) | {inn}
                        if self._feasible_twin_swap(trial, rules):
                            chosen = trial
                            changed = True
                            break
        return sorted(chosen)

    def _feasible_twin_swap(self, squad: set[int], rules: Ruleset) -> bool:
        pool = self.problem.pool
        per_club = Counter(pool.player(p).club for p in squad)
        if max(per_club.values()) > rules.max_per_club:
            return False
        return all(len(cut.players & squad) <= cut.max_kept for cut in self.cuts)


def _problem(
    pool: Pool,
    ruleset: Ruleset,
    rounds: Iterable[int],
    budget: int | None,
    locks: Iterable[int],
    excludes: Iterable[int],
    owned: Iterable[int] = (),
) -> DraftProblem:
    horizon = sorted(set(rounds))
    return DraftProblem(
        pool=pool.restrict(horizon),
        ruleset=ruleset,
        budget=budget if budget is not None else ruleset.budget_for(horizon[0]),
        locks=frozenset(locks),
        excludes=frozenset(excludes),
        owned=frozenset(owned),
    )


def round_draft(
    pool: Pool,
    ruleset: Ruleset,
    round_no: int,
    *,
    budget: int | None = None,
    locks: Iterable[int] = (),
    excludes: Iterable[int] = (),
    owned: Iterable[int] = (),
    time_limit: float | None = None,
) -> Solution | None:
    """The best squad for one round (free-change rounds). Among equal squads the
    `owned` players (the current squad) are kept."""
    problem = _problem(pool, ruleset, [round_no], budget, locks, excludes, owned)
    return DraftModel(problem).solve(time_limit=time_limit)


def phase_draft(
    pool: Pool,
    ruleset: Ruleset,
    rounds: Iterable[int],
    *,
    budget: int | None = None,
    locks: Iterable[int] = (),
    excludes: Iterable[int] = (),
    time_limit: float | None = None,
) -> Solution | None:
    """The best locked squad over a horizon, re-picking each round's lineup inside the solve."""
    problem = _problem(pool, ruleset, rounds, budget, locks, excludes)
    return DraftModel(problem).solve(time_limit=time_limit)


def core_players(solution: Solution, min_starts: int | None = None) -> frozenset[int]:
    """Players who start in at least half the horizon's rounds: the squad's scoring core."""
    need = min_starts if min_starts is not None else math.ceil(len(solution.lineups) / 2)
    starts = Counter(p for lu in solution.lineups for p in lu.starters)
    return frozenset(p for p in solution.squad if starts[p] >= need)


def alternatives(
    problem: DraftProblem,
    count: int,
    *,
    min_diff: int = 3,
    over: str = "core",
    time_limit: float | None = None,
) -> list[Solution]:
    """The optimum plus the next best squads, each differing from every earlier one.

    `over="squad"` cuts on all 18 players (fillers can make the difference);
    `over="core"` cuts on each earlier squad's scoring core, so an alternative must
    change players who actually start.
    """
    if over not in ("core", "squad"):
        raise ValueError("over must be 'core' or 'squad'")
    model = DraftModel(problem)
    found: list[Solution] = []
    while len(found) < count:
        sol = model.solve(time_limit=time_limit)
        if sol is None:
            break
        found.append(sol)
        cut = core_players(sol) if over == "core" else frozenset(sol.squad)
        if len(cut) < min_diff:
            break
        model.add_cut(cut, min_diff)
    return found
