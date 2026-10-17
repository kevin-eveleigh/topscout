"""Transfer model: exact against brute force over every single swap (t_max = 1)."""

from __future__ import annotations

import dataclasses
from collections import Counter

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from engine import _mip
from engine.draft import round_draft
from engine.scoring import squad_value
from engine.transfer import score_plan, transfer, transfer_options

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


@settings(max_examples=20)
@given(st.data())
def test_a_given_plan_scores_as_the_model_scored_it(rules, data):
    """The golden-sub calculator scores a user's plan with score_plan: the same units the
    transfer model reports for its own plan, and keeping is the same either way."""
    pool, budget, roster = data.draw(scenarios(rules))
    if roster is None:
        return
    bonus = data.draw(st.sampled_from([0, 5, 20]))
    plan = transfer(pool, rules, roster.squad, ROUNDS, t_max=2, unused_bonus=bonus, budget=budget)
    again = score_plan(pool, rules, roster.squad, ROUNDS, plan.swaps, unused_bonus=bonus)
    assert (again.plan_units, again.keep_units) == (plan.plan_units, plan.keep_units)
    assert score_plan(pool, rules, roster.squad, ROUNDS, (), unused_bonus=bonus).gain_units == 0


@settings(max_examples=20)
@given(st.data())
def test_swaps_limited_to_the_first_round_happen_then(rules, data):
    """Owner, 2026-10-17: a golden sub is always made for the next round."""
    pool, budget, roster = data.draw(scenarios(rules))
    if roster is None:
        return
    kw = dict(t_max=2, unused_bonus=5, budget=budget)
    now = transfer(pool, rules, roster.squad, ROUNDS, swap_rounds=[ROUNDS[0]], **kw)
    free = transfer(pool, rules, roster.squad, ROUNDS, **kw)
    assert all(s.round == ROUNDS[0] for s in now.swaps)
    assert 0 <= now.gain_units <= free.gain_units


REAL_SOLVE = _mip.Mip.solve


def _cut_short_on(values, calls):
    """Mip.solve whose first call stops at its time limit on the plan `values`."""

    def solve(self, *, time_limit=None, start=None):
        calls.append(time_limit)
        raw = REAL_SOLVE(self, time_limit=time_limit, start=start)
        if len(calls) > 1:
            return raw
        return dataclasses.replace(raw, status="time_limit", values=values)

    return solve


@settings(max_examples=10)
@given(data=st.data())
def test_a_solve_cut_short_never_advises_worse_than_keeping(rules, data):
    """2026-10-11: a best-plan solve stopped at its time limit on a plan 502 points worse
    than keeping, while the next solves found +244. A cut-short plan worse than keeping
    is keep, and that unproven keep is asked again with the longer limit."""
    pool, budget, roster = data.draw(scenarios(rules))
    if roster is None:
        return
    seen = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            _mip.Mip, "solve", lambda self, **kw: seen.append(REAL_SOLVE(self, **kw)) or seen[-1]
        )
        free = transfer(pool, rules, roster.squad, ROUNDS, t_max=1, unused_bonus=0, budget=budget)
    if not free.swaps:
        return
    # The same plan with every swap forfeiting a huge bonus: far worse than keeping.
    calls = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(_mip.Mip, "solve", _cut_short_on(seen[-1].values, calls))
        plans = transfer_options(
            pool, rules, roster.squad, ROUNDS, n=3, t_max=1, unused_bonus=10**6, budget=budget,
            time_limit=1, next_time_limit=60,
        )  # fmt: skip
    assert calls == [1, 60]  # the unproven keep was asked again, with the longer limit
    assert [p.swaps for p in plans] == [()]
    assert plans[0].gain_units == 0 and plans[0].info.status == "time_limit"
