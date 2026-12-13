"""W4 / R1: among equal squads the solver keeps players already in the squad.

Tribune fillers (cheapest price, 0 xp) are exact twins, so without an owned set the
solver picks the lowest ids. With an owned set it must keep the owned twins, in the
MIP tie-break and in the post-solve twin swap (`_canonical`) alike.
"""

from __future__ import annotations

from engine.draft import DraftModel, DraftProblem, round_draft
from engine.pool import Player, Pool
from engine.ruleset import POSITIONS

import run365

FILLER = 500_000


def twin_pool(rules) -> Pool:
    """Per position: `need` scorers with distinct xp, then four 0-xp fillers per position.

    The budget below only fits the scorers that start plus fillers on the bench, so the
    tribune places go to fillers, which are twins of each other.
    """
    players, xp = [], {}
    pid, club = 1, 0
    for pos in POSITIONS:
        need = rules.positions[pos]
        for k in range(need):
            club += 1
            players.append(Player(pid, pos, club % 17 + 1, 4_000_000))
            xp[(pid, 1)] = 10 - k
            pid += 1
        for _ in range(4):
            club += 1
            players.append(Player(pid, pos, club % 17 + 1, FILLER))
            pid += 1
    return Pool.build(players, [1], xp)


def fillers(pool: Pool, squad) -> set[int]:
    return {p for p in squad if pool.player(p).price == FILLER}


def test_owned_twin_fillers_are_kept(rules):
    pool = twin_pool(rules)
    budget = 11 * 4_000_000 + 7 * FILLER
    plain = round_draft(pool, rules, 1, budget=budget)
    chosen = fillers(pool, plain.squad)
    assert chosen, "the test pool must put fillers in the squad"
    every = {p.id for p in pool.players if p.price == FILLER}
    # Own the highest-id fillers instead: the plain solve never picks them.
    by_pos: dict[str, list[int]] = {}
    for p in sorted(every, reverse=True):
        by_pos.setdefault(pool.player(p).position, []).append(p)
    need = {pos: sum(1 for p in chosen if pool.player(p).position == pos) for pos in POSITIONS}
    owned = {p for pos, ids in by_pos.items() for p in ids[: need[pos]]}
    assert owned.isdisjoint(chosen)

    kept = round_draft(pool, rules, 1, budget=budget, owned=owned | set(plain.squad) - chosen)
    assert kept.units == plain.units
    assert fillers(pool, kept.squad) == owned


def test_twin_swap_alone_respects_owned(rules):
    """Without the MIP tie-break the post-solve swap alone must still keep owned twins."""
    pool = twin_pool(rules)
    budget = 11 * 4_000_000 + 7 * FILLER
    plain = round_draft(pool, rules, 1, budget=budget)
    chosen = fillers(pool, plain.squad)
    others = {p.id for p in pool.players if p.price == FILLER} - chosen
    swap_in = {
        max(o for o in others if pool.player(o).position == pool.player(c).position) for c in chosen
    }
    owned = (set(plain.squad) - chosen) | swap_in
    model = DraftModel(DraftProblem(pool, rules, budget, owned=frozenset(owned)), tie_break=False)
    sol = model.solve()
    assert sol is not None
    for pos in POSITIONS:
        owned_pos = {p for p in swap_in if pool.player(p).position == pos}
        got = {p for p in fillers(pool, sol.squad) if pool.player(p).position == pos}
        assert owned_pos <= got


def test_owned_outside_the_pool_is_ignored(rules):
    pool = twin_pool(rules)
    budget = 11 * 4_000_000 + 7 * FILLER
    plain = round_draft(pool, rules, 1, budget=budget)
    again = round_draft(pool, rules, 1, budget=budget, owned={999_999})
    assert again.canonical_json() == plain.canonical_json()


def test_owned_never_trades_value(rules):
    """Owning weaker players changes nothing when they are not as good."""
    pool = run365.pool("0831")
    plain = round_draft(pool, rules, 5)
    weak = [p.id for p in pool.players if p.id not in plain.squad][:18]
    owned = round_draft(pool, rules, 5, owned=weak)
    assert owned.units == plain.units


def test_empty_owned_is_todays_answer(rules):
    pool = run365.pool("0831")
    assert (
        round_draft(pool, rules, 5, owned=()).canonical_json()
        == round_draft(pool, rules, 5).canonical_json()
    )
