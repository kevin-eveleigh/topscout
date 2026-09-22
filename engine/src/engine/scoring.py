"""Exact scoring of a fixed squad, without a solver.

For a fixed squad and round the best lineup has a closed form, given
starter >= bench >= tribune = 0 (the ruleset enforces this):
- For a given formation, the starters are the top-k of each position. Swapping a
  higher-xp non-starter in for a lower-xp starter of the same position gains at
  least (1 - bench) x the difference, and can only raise the best starter.
- The bench is the best `bench` players of the rest.
- The captain is the best starter.
Enumerating the few legal formations is therefore exact (tests check it against
exhaustive enumeration). Ties break on the lower player id, so the result is canonical.

The MILP models use this as a built-in cross-check: their objective must equal the
oracle's value for the squad they return.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from engine.pool import Pool
from engine.ruleset import POSITIONS, Ruleset
from engine.solution import RoundLineup


def best_lineup(pool: Pool, ruleset: Ruleset, squad: Iterable[int], round_no: int) -> RoundLineup:
    ids = sorted(set(squad))
    j = pool.round_index(round_no)
    xp = {pid: int(pool.xp[pool.index(pid), j]) for pid in ids}
    rank = sorted(ids, key=lambda pid: (-xp[pid], pid))
    by_pos: dict[str, list[int]] = {pos: [] for pos in POSITIONS}
    for pid in rank:
        by_pos[pool.player(pid).position].append(pid)
    w_s, w_b, w_c = ruleset.unit_weights(round_no)

    best: RoundLineup | None = None
    for counts in ruleset.formations():
        if any(len(by_pos[pos]) < k for pos, k in zip(POSITIONS, counts, strict=True)):
            continue
        starters = [
            pid for pos, k in zip(POSITIONS, counts, strict=True) for pid in by_pos[pos][:k]
        ]
        chosen = set(starters)
        rest = [pid for pid in rank if pid not in chosen]
        bench = rest[: ruleset.bench]
        tribune = rest[ruleset.bench :]
        captain = min(starters, key=lambda pid: (-xp[pid], pid))
        units = (
            w_s * sum(xp[p] for p in starters) + w_b * sum(xp[p] for p in bench) + w_c * xp[captain]
        )
        if best is None or units > best.units:
            best = RoundLineup(
                round=round_no,
                starters=tuple(sorted(starters)),
                bench=tuple(sorted(bench)),
                tribune=tuple(sorted(tribune)),
                captain=captain,
                units=units,
            )
    if best is None:
        raise ValueError("no legal formation for this squad")
    return best


def squad_value(
    pool: Pool, ruleset: Ruleset, squad: Iterable[int], rounds: Sequence[int] | None = None
) -> tuple[int, tuple[RoundLineup, ...]]:
    """Total units and per-round best lineups of a fixed squad over `rounds`."""
    ids = tuple(sorted(set(squad)))
    lineups = tuple(best_lineup(pool, ruleset, ids, r) for r in (rounds or pool.rounds))
    return sum(lu.units for lu in lineups), lineups


def lineup_units(pool: Pool, ruleset: Ruleset, lineup: RoundLineup) -> int:
    """Units a given lineup scores (no optimisation), for scoring an arbitrary lineup."""
    j = pool.round_index(lineup.round)
    w_s, w_b, w_c = ruleset.unit_weights(lineup.round)

    def xp(pid: int) -> int:
        return int(pool.xp[pool.index(pid), j])

    return (
        w_s * sum(xp(p) for p in lineup.starters)
        + w_b * sum(xp(p) for p in lineup.bench)
        + w_c * xp(lineup.captain)
    )
