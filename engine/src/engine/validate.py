"""Rule validation, independent of the solver (D8: solver-feasible <=> validator-valid).

Each function returns a list of human-readable violations; an empty list means valid.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

from engine.pool import Pool
from engine.ruleset import POSITIONS, Ruleset
from engine.solution import RoundLineup


def validate_squad(
    pool: Pool,
    ruleset: Ruleset,
    squad: Iterable[int],
    budget: int,
    *,
    locks: Iterable[int] = (),
    excludes: Iterable[int] = (),
) -> list[str]:
    ids = list(squad)
    problems: list[str] = []
    if len(ids) != len(set(ids)):
        problems.append("squad lists a player twice")
    missing = [pid for pid in ids if pid not in pool]
    if missing:
        return [*problems, f"players not in the pool: {missing}"]
    players = [pool.player(pid) for pid in set(ids)]
    if len(players) != ruleset.squad_size:
        problems.append(f"squad has {len(players)} players, needs {ruleset.squad_size}")
    per_pos = Counter(p.position for p in players)
    for pos, need in ruleset.positions.items():
        if per_pos[pos] != need:
            problems.append(f"{pos}: {per_pos[pos]} players, needs {need}")
    cost = sum(p.price for p in players)
    if cost > budget:
        problems.append(f"squad costs {cost}, over the budget of {budget}")
    for club, n in Counter(p.club for p in players).items():
        if n > ruleset.max_per_club:
            problems.append(f"club {club}: {n} players, max {ruleset.max_per_club}")
    chosen = set(ids)
    for pid in locks:
        if pid not in chosen:
            problems.append(f"locked player {pid} is missing")
    for pid in excludes:
        if pid in chosen:
            problems.append(f"excluded player {pid} is in the squad")
    return problems


def validate_lineup(
    pool: Pool, ruleset: Ruleset, squad: Iterable[int], lineup: RoundLineup
) -> list[str]:
    problems: list[str] = []
    squad_ids = set(squad)
    roles = [lineup.starters, lineup.bench, lineup.tribune]
    listed = [pid for role in roles for pid in role]
    if len(listed) != len(set(listed)):
        problems.append("a player holds two roles")
    if set(listed) != squad_ids:
        problems.append("roles do not cover exactly the squad")
    for name, role, need in zip(
        ("starters", "bench", "tribune"),
        roles,
        (ruleset.starters, ruleset.bench, ruleset.tribune),
        strict=True,
    ):
        if len(role) != need:
            problems.append(f"{name}: {len(role)}, needs {need}")
    if any(pid not in pool for pid in listed):
        return [*problems, "a lineup player is not in the pool"]
    per_pos = Counter(pool.player(pid).position for pid in lineup.starters)
    for pos in POSITIONS:
        lo, hi = ruleset.formation_bounds[pos]
        if not lo <= per_pos[pos] <= hi:
            problems.append(f"{per_pos[pos]} starting {pos}, needs {lo}-{hi}")
    if lineup.captain not in lineup.starters:
        problems.append("the captain is not a starter")
    return problems
