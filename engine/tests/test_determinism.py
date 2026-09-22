"""D9: the same question gets the same answer, byte for byte.

Each model runs 20 times and must produce identical canonical JSON. The permutation
tests shuffle the input order, which must not change anything either.
"""

from __future__ import annotations

import json
import random

import pytest

from engine.decisions import decision_cost
from engine.draft import DraftModel, DraftProblem, phase_draft, round_draft
from engine.lineup import lineup
from engine.pool import Pool
from engine.transfer import transfer

import run365

RUNS = 20


def same_every_time(make) -> str:
    outputs = {make() for _ in range(RUNS)}
    assert len(outputs) == 1, f"{len(outputs)} different outputs in {RUNS} runs"
    return outputs.pop()


def shuffled_pool(snapshot: str, seed: int) -> Pool:
    base = run365.pool(snapshot)
    players = list(base.players)
    random.Random(seed).shuffle(players)
    items = list(run365.xp_points().items())
    random.Random(seed + 1).shuffle(items)
    return Pool.build(players, reversed(run365.HORIZON), dict(items))


def test_lineup_is_deterministic(rules):
    pool = run365.pool("0831")
    squad = run365.old_squads()[0].players
    same_every_time(lambda: json.dumps(lineup(pool, rules, squad, 11)[0].__dict__))


def test_round_draft_is_deterministic(rules):
    pool = run365.pool("0831")
    same_every_time(lambda: round_draft(pool, rules, 5).canonical_json())


def test_round_draft_ignores_input_order(rules):
    expected = round_draft(run365.pool("0831"), rules, 5).canonical_json()
    for seed in range(5):
        assert round_draft(shuffled_pool("0831", seed), rules, 5).canonical_json() == expected


@pytest.mark.slow
def test_phase_draft_is_deterministic(rules):
    pool = run365.pool("0831")
    same_every_time(lambda: phase_draft(pool, rules, run365.HORIZON).canonical_json())


@pytest.mark.slow
def test_phase_draft_ignores_input_order(rules):
    expected = phase_draft(run365.pool("0831"), rules, run365.HORIZON).canonical_json()
    shuffled = shuffled_pool("0831", 42)
    assert phase_draft(shuffled, rules, run365.HORIZON).canonical_json() == expected


@pytest.mark.slow
def test_decision_cost_is_deterministic_and_history_free(rules):
    """A reused model answers the same question the same way whatever was asked before."""
    pool = run365.pool("0831").restrict(run365.HORIZON)
    model = DraftModel(DraftProblem(pool, rules, 48_000_000))
    base = model.solve()
    others = [169, 162, 164, 206, 215]  # other questions interleaved between repeats

    def ask() -> str:
        other = others[len(asked) % len(others)]
        decision_cost(model, base, other, "exclude")
        asked.append(other)
        cost = decision_cost(model, base, 580, "exclude")
        return json.dumps([cost.cost_units, cost.solution.canonical()], sort_keys=True)

    asked: list[int] = []
    same_every_time(ask)


@pytest.mark.slow
def test_transfer_is_deterministic(rules):
    pool = run365.pool("0904")
    roster = phase_draft(pool, rules, run365.HORIZON).squad
    later = list(range(8, 18))

    def plan() -> str:
        p = transfer(pool, rules, roster, later, t_max=2, unused_bonus=250, budget=48_000_000)
        return json.dumps([[s.__dict__ for s in p.swaps], p.plan_units, p.keep_units])

    same_every_time(plan)
