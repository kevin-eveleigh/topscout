"""Lineup model and exact oracle: property tests against exhaustive enumeration."""

from __future__ import annotations

from itertools import combinations

from hypothesis import given
from hypothesis import strategies as st

from engine.lineup import lineup
from engine.ruleset import POSITIONS
from engine.scoring import best_lineup
from engine.validate import validate_lineup

from strategies import squads


def brute_force_best(pool, rules, squad, round_no) -> int:
    """Try every starters/bench/captain assignment (small squads only)."""
    j = pool.round_index(round_no)
    xp = {p: int(pool.xp[pool.index(p), j]) for p in squad}
    w_s, w_b, w_c = rules.unit_weights(round_no)
    bounds = rules.formation_bounds
    best = None
    for starters in combinations(squad, rules.starters):
        per_pos = {pos: 0 for pos in POSITIONS}
        for p in starters:
            per_pos[pool.player(p).position] += 1
        if any(not bounds[pos][0] <= per_pos[pos] <= bounds[pos][1] for pos in POSITIONS):
            continue
        rest = [p for p in squad if p not in starters]
        for bench in combinations(rest, rules.bench):
            base = w_s * sum(xp[p] for p in starters) + w_b * sum(xp[p] for p in bench)
            value = base + w_c * max(xp[p] for p in starters)
            best = value if best is None else max(best, value)
    return best


@given(st.data())
def test_oracle_matches_exhaustive_enumeration(mini_rules, data):
    pool, squad = data.draw(squads(mini_rules, rounds=(3, 4)))
    for r in pool.rounds:  # round 4 is a super-captain round in the mini game
        assert best_lineup(pool, mini_rules, squad, r).units == brute_force_best(
            pool, mini_rules, squad, r
        )


@given(st.data())
def test_any_legal_roster_gets_a_valid_optimal_lineup(rules, data):
    pool, squad = data.draw(squads(rules, rounds=(10, 11)))
    for r in pool.rounds:
        found, info = lineup(pool, rules, squad, r)
        assert info.status == "optimal"
        assert validate_lineup(pool, rules, squad, found) == []
        assert found.units == best_lineup(pool, rules, squad, r).units


@given(st.data())
def test_mini_lineup_model_is_optimal(mini_rules, data):
    pool, squad = data.draw(squads(mini_rules, rounds=(3, 4)))
    for r in pool.rounds:
        found, _ = lineup(pool, mini_rules, squad, r)
        assert validate_lineup(pool, mini_rules, squad, found) == []
        assert found.units == brute_force_best(pool, mini_rules, squad, r)


@given(st.data())
def test_oracle_lineups_are_valid_and_captain_is_best_starter(rules, data):
    pool, squad = data.draw(squads(rules, rounds=(11,)))
    lu = best_lineup(pool, rules, squad, 11)
    assert validate_lineup(pool, rules, squad, lu) == []
    top = max(pool.xp_of(p, 11) for p in lu.starters)
    assert pool.xp_of(lu.captain, 11) == top
