"""Hypothesis strategies: random pools that always admit a legal squad."""

from __future__ import annotations

from hypothesis import strategies as st

from engine.pool import Player, Pool
from engine.ruleset import POSITIONS, Ruleset

XP = st.integers(min_value=0, max_value=12_000)  # centi-points; real max is ~11,500


@st.composite
def pools(draw, ruleset: Ruleset, *, extra: int = 1, rounds=(5, 11), clubs: int = 9) -> Pool:
    """`extra` spare players per position on top of what a squad needs."""
    players: list[Player] = []
    pid = 1
    for pos in POSITIONS:
        for _ in range(ruleset.positions[pos] + draw(st.integers(0, extra))):
            price = draw(st.sampled_from([500_000, 1_000_000, 1_500_000, 2_500_000, 4_000_000]))
            players.append(Player(pid, pos, draw(st.integers(1, clubs)), price))
            pid += draw(st.integers(1, 3))  # gaps, like real ids
    xp = {(p.id, r): str(draw(XP) / 100) for p in players for r in rounds}
    return Pool.build(players, rounds, xp)


@st.composite
def squads(draw, ruleset: Ruleset, *, rounds=(5, 11)) -> tuple[Pool, tuple[int, ...]]:
    """A pool that is exactly one squad (any roster, legal composition)."""
    pool = draw(pools(ruleset, extra=0, rounds=rounds))
    return pool, tuple(p.id for p in pool.players)


def budget_for(draw, pool: Pool, ruleset: Ruleset) -> int:
    """A budget between the cheapest and the dearest possible squad, so it binds sometimes."""
    cheap = dear = 0
    for pos in POSITIONS:
        prices = sorted(p.price for p in pool.players if p.position == pos)
        need = ruleset.positions[pos]
        cheap += sum(prices[:need])
        dear += sum(prices[-need:])
    frac = draw(st.integers(40, 110)) / 100
    return int(cheap + frac * (dear - cheap))
