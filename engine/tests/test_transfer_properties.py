"""Transfer model: exact against brute force over every single swap (t_max = 1)."""

from __future__ import annotations

from collections import Counter

from hypothesis import given, settings
from hypothesis import strategies as st

from engine.draft import round_draft
from engine.scoring import squad_value
from engine.transfer import transfer, transfer_options

from strategies import budget_for, pools

ROUNDS = (10, 11, 12)


@st.composite
def scenarios(draw, rules):
    pool = draw(pools(rules, extra=1, rounds=ROUNDS))
    budget = budget_for(draw, pool, rules)
    start = draw(st.sampled_from(ROUNDS))
    roster = round_draft(pool, rules, start, budget=budget)  # a legal roster, good for one round
    return pool, budget, roster


def brute_force_one_swap(pool, rules, roster, budget, bonus, unbuyable=frozenset()):
    keep, by_pair = single_swaps(pool, rules, roster, budget, bonus, unbuyable)
    return max([keep, *by_pair.values()])


def single_swaps(pool, rules, roster, budget, bonus, unbuyable=frozenset()):
    """Keeping the roster, and each legal (out, in) pair at its best round, in units."""
    penalty = bonus * 100 * rules.scale
    per_round = {r: squad_value(pool, rules, roster, [r])[0] for r in ROUNDS}
    keep = sum(per_round.values())
    by_pair: dict[tuple[int, int], int] = {}
    members = set(roster)
    cost = sum(pool.player(p).price for p in roster)
    for i in range(len(ROUNDS)):
        before = sum(per_round[q] for q in ROUNDS[:i])
        for out in roster:
            for p in pool.players:
                if p.id in members or p.id in unbuyable or p.position != pool.player(out).position:
                    continue
                if cost - pool.player(out).price + p.price > budget:
                    continue
                trial = (members - {out}) | {p.id}
                if max(Counter(pool.player(q).club for q in trial).values()) > rules.max_per_club:
                    continue
                after, _ = squad_value(pool, rules, trial, ROUNDS[i:])
                value = before + after - penalty
                by_pair[out, p.id] = max(by_pair.get((out, p.id), value), value)
    return keep, by_pair


@settings(max_examples=40)
@given(st.data())
def test_single_swap_plan_is_exact(rules, data):
    pool, budget, roster = data.draw(scenarios(rules))
    if roster is None:
        return
    bonus = data.draw(st.sampled_from([0, 5, 20, 250]))
    plan = transfer(pool, rules, roster.squad, ROUNDS, t_max=1, unused_bonus=bonus, budget=budget)
    assert plan.info.status == "optimal"
    assert len(plan.swaps) <= 1
    assert plan.plan_units == brute_force_one_swap(pool, rules, roster.squad, budget, bonus)
    assert plan.gain_units >= 0  # keeping the roster is always allowed


@settings(max_examples=30)
@given(st.data())
def test_options_are_the_best_distinct_single_swaps(rules, data):
    pool, budget, roster = data.draw(scenarios(rules))
    if roster is None:
        return
    bonus = data.draw(st.sampled_from([0, 5, 20]))
    options = transfer_options(
        pool, rules, roster.squad, ROUNDS, n=3, t_max=1, unused_bonus=bonus, budget=budget
    )
    keep, by_pair = single_swaps(pool, rules, roster.squad, budget, bonus)
    better = sorted((v - keep for v in by_pair.values() if v > keep), reverse=True)
    if not better:
        assert len(options) == 1 and options[0].swaps == ()  # keep
        return
    assert [o.gain_units for o in options] == better[:3]
    moves = [(s.out, s.inn) for o in options for s in o.swaps]
    assert len(moves) == len(set(moves)) == len(options)


@settings(max_examples=30)
@given(st.data())
def test_swaps_respect_limits_positions_and_unbuyable_players(rules, data):
    pool, budget, roster = data.draw(scenarios(rules))
    if roster is None:
        return
    outsiders = [p.id for p in pool.players if p.id not in roster.squad]
    pick = st.lists(st.sampled_from(outsiders), max_size=3) if outsiders else st.just([])
    unbuyable = frozenset(data.draw(pick))
    one = transfer(pool, rules, roster.squad, ROUNDS, t_max=1, unused_bonus=5, budget=budget)
    two = transfer(
        pool, rules, roster.squad, ROUNDS,
        t_max=2, unused_bonus=5, budget=budget, unbuyable=unbuyable,
    )  # fmt: skip
    assert len(two.swaps) <= 2
    for swap in two.swaps:
        assert pool.player(swap.out).position == pool.player(swap.inn).position
        assert swap.inn not in unbuyable
    if not unbuyable:
        assert two.plan_units >= one.plan_units


@settings(max_examples=20)
@given(st.data())
def test_no_swap_when_the_bonus_outweighs_any_gain(rules, data):
    pool, budget, roster = data.draw(scenarios(rules))
    if roster is None:
        return
    plan = transfer(pool, rules, roster.squad, ROUNDS, t_max=2, unused_bonus=10**6, budget=budget)
    assert plan.swaps == () and plan.gain_units == 0
