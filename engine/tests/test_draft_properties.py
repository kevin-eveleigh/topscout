"""Draft models, decision costs and alternatives, checked against brute force on tiny pools."""

from __future__ import annotations

from collections import Counter
from itertools import combinations, product

from hypothesis import given, settings
from hypothesis import strategies as st

from engine.decisions import decision_cost
from engine.draft import DraftModel, DraftProblem, alternatives, phase_draft, round_draft
from engine.ruleset import POSITIONS
from engine.scoring import squad_value
from engine.validate import validate_lineup, validate_squad

from strategies import budget_for, pools


def all_squads(pool, rules, budget, locks=frozenset(), excludes=frozenset()):
    by_pos = {
        pos: [p.id for p in pool.players if p.position == pos and p.id not in excludes]
        for pos in POSITIONS
    }
    for parts in product(*(combinations(by_pos[pos], rules.positions[pos]) for pos in POSITIONS)):
        squad = tuple(sorted(p for part in parts for p in part))
        if not locks <= set(squad):
            continue
        if sum(pool.player(p).price for p in squad) > budget:
            continue
        if max(Counter(pool.player(p).club for p in squad).values()) > rules.max_per_club:
            continue
        yield squad


def brute_force(pool, rules, budget, locks=frozenset(), excludes=frozenset()):
    best = None
    for squad in all_squads(pool, rules, budget, locks, excludes):
        units, _ = squad_value(pool, rules, squad)
        best = units if best is None else max(best, units)
    return best


@st.composite
def problems(draw, rules):
    pool = draw(pools(rules, extra=1))
    ids = [p.id for p in pool.players]
    locks = frozenset(draw(st.lists(st.sampled_from(ids), max_size=2)))
    excludes = frozenset(draw(st.lists(st.sampled_from(ids), max_size=2))) - locks
    return DraftProblem(pool, rules, budget_for(draw, pool, rules), locks, excludes)


@settings(max_examples=60)
@given(st.data())
def test_draft_is_valid_and_optimal(rules, data):
    problem = data.draw(problems(rules))
    pool = problem.pool
    sol = DraftModel(problem).solve()
    expected = brute_force(pool, rules, problem.budget, problem.locks, problem.excludes)
    if expected is None:
        assert sol is None
        return
    assert sol is not None and sol.info.status == "optimal"
    assert sol.units == expected
    assert (
        validate_squad(
            pool, rules, sol.squad, problem.budget, locks=problem.locks, excludes=problem.excludes
        )
        == []
    )
    for lu in sol.lineups:
        assert validate_lineup(pool, rules, sol.squad, lu) == []


@settings(max_examples=60)
@given(st.data())
def test_decision_costs_are_exact_nonnegative_and_bracketed(rules, data):
    problem = data.draw(problems(rules))
    model = DraftModel(problem)
    base = model.solve()
    if base is None:
        return
    candidates = [
        p.id for p in problem.pool.players if p.id not in problem.locks | problem.excludes
    ]
    player = data.draw(st.sampled_from(candidates))
    decision = data.draw(st.sampled_from(["include", "exclude"]))
    cost = decision_cost(model, base, player, decision)
    if (decision == "include") == (player in base.squad):
        assert cost.status == "free" and cost.cost_units == 0
        return
    locks = problem.locks | ({player} if decision == "include" else set())
    excludes = problem.excludes | ({player} if decision == "exclude" else set())
    restricted = brute_force(problem.pool, rules, problem.budget, locks, excludes)
    if restricted is None:
        assert cost.status == "infeasible"
        return
    assert cost.status == "optimal"
    assert cost.cost_units == base.units - restricted >= 0
    if cost.patch_cost_units is not None:
        assert cost.patch_cost_units >= cost.cost_units
    assert cost.lp_cost_units <= cost.cost_units + 0.5
    # The model is reusable: the baseline is unchanged after the question.
    assert model.solve().units == base.units


@settings(max_examples=20)
@given(st.data())
def test_alternatives_differ_and_descend(rules, data):
    problem = data.draw(problems(rules))
    over = data.draw(st.sampled_from(["squad", "core"]))
    found = alternatives(problem, 4, min_diff=2, over=over)
    values = [s.units for s in found]
    assert values == sorted(values, reverse=True)
    for i, later in enumerate(found):
        for earlier in found[:i]:
            if over == "squad":
                assert len(set(earlier.squad) - set(later.squad)) >= 2
    if len(found) >= 2 and over == "squad":
        first = set(found[0].squad)
        best_second = None
        for squad in all_squads(
            problem.pool, rules, problem.budget, problem.locks, problem.excludes
        ):
            if len(first - set(squad)) >= 2:
                units, _ = squad_value(problem.pool, rules, squad)
                best_second = units if best_second is None else max(best_second, units)
        assert found[1].units == best_second


@settings(max_examples=20)
@given(st.data())
def test_more_budget_never_hurts(rules, data):
    pool = data.draw(pools(rules, extra=1))
    budget = budget_for(data.draw, pool, rules)
    low = phase_draft(pool, rules, pool.rounds, budget=budget)
    high = phase_draft(pool, rules, pool.rounds, budget=budget + 2_000_000)
    if low is not None:
        assert high is not None and high.units >= low.units


@settings(max_examples=20)
@given(st.data())
def test_phase_value_is_at_least_the_best_single_round_squad_kept(rules, data):
    """Keeping any round-optimal squad for the whole horizon is feasible for the phase draft."""
    pool = data.draw(pools(rules, extra=1))
    budget = budget_for(data.draw, pool, rules)
    phase = phase_draft(pool, rules, pool.rounds, budget=budget)
    if phase is None:
        return
    for r in pool.rounds:
        one = round_draft(pool, rules, r, budget=budget)
        kept, _ = squad_value(pool, rules, one.squad)
        assert phase.units >= kept
