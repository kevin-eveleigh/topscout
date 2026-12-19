"""Golden run-365 fixtures: real-data results locked against regression.

Regenerate after an intended change with `TOPSCOUT_UPDATE_GOLDEN=1 uv run pytest -m slow`,
and review the diff: every number here is quoted in docs/spike-results.md.
"""

from __future__ import annotations

import json
import os
from functools import cache
from pathlib import Path

import pytest

from engine.decisions import decision_cost
from engine.draft import DraftModel, DraftProblem, phase_draft, round_draft
from engine.lineup import lineup
from engine.pool import Pool
from engine.scoring import squad_value
from engine.transfer import transfer
from engine.validate import validate_lineup, validate_squad

import run365

GOLDEN = Path(__file__).parent / "golden" / "run365.json"
RULES_V2 = Path(__file__).parent / "golden" / "ruleset-2026-27-v2.yaml"
UPDATE = os.environ.get("TOPSCOUT_UPDATE_GOLDEN") == "1"
PEPI, UEDA = 580, 92
BUDGET = 48_000_000


def _golden() -> dict:
    return json.loads(GOLDEN.read_text()) if GOLDEN.exists() else {}


def check(key: str, value) -> None:
    value = json.loads(json.dumps(value))  # tuples -> lists, as stored
    data = _golden()
    if UPDATE:
        data[key] = value
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
        return
    assert key in data, f"no golden value for {key}; run with TOPSCOUT_UPDATE_GOLDEN=1"
    assert value == data[key]


@cache
def phase_optimum(snapshot: str):
    return phase_draft(run365.pool(snapshot), rules_(), run365.HORIZON)


@cache
def rules_():
    """The ruleset these numbers were recorded with: 2026-27 v2 (second half 50M), frozen,
    so a later amendment of the season's rules (v3: 45M) leaves the spike's results alone."""
    import yaml

    from engine.ruleset import from_mapping

    return from_mapping(yaml.safe_load(RULES_V2.read_text(encoding="utf-8")))


@pytest.fixture(scope="module")
def rules():
    return rules_()


def test_round_draft_round_5(rules):
    pool = run365.pool("0831")
    sol = round_draft(pool, rules, 5)
    assert validate_squad(pool, rules, sol.squad, BUDGET) == []
    check("round_draft_r5_0831", sol.canonical())


def test_old_best_squad_lineup_in_a_super_captain_round(rules):
    pool = run365.pool("0831")
    old = run365.old_squads()[0]
    found, info = lineup(pool, rules, old.players, 11)
    assert info.status == "optimal"
    assert validate_lineup(pool, rules, old.players, found) == []
    check("lineup_old19_r11", found.__dict__ | {"starters": list(found.starters)})


@pytest.mark.slow
@pytest.mark.parametrize("snapshot", ["0831", "0904"])
def test_phase_draft(rules, snapshot):
    pool = run365.pool(snapshot)
    sol = phase_optimum(snapshot)
    assert sol.info.status == "optimal"
    assert validate_squad(pool, rules, sol.squad, BUDGET) == []
    for lu in sol.lineups:
        assert validate_lineup(pool, rules, sol.squad, lu) == []
    check(f"phase_draft_{snapshot}", sol.canonical())


@pytest.mark.slow
def test_milp_beats_every_old_squad_under_the_v3_objective(rules):
    """Sanity only: an old squad is a feasible point, so this failing means a model bug."""
    pool = run365.pool("0831")
    runs = run365.old_sample_runs()
    best_by_run: dict[int, int] = {}
    for old in run365.old_squads():
        assert validate_squad(
            pool, rules, old.players, BUDGET,
            locks=runs[old.sample_run_id]["locked"], excludes=runs[old.sample_run_id]["excluded"],
        ) == []  # fmt: skip
        units, _ = squad_value(pool, rules, old.players)
        best_by_run[old.sample_run_id] = max(best_by_run.get(old.sample_run_id, 0), units)
    assert phase_optimum("0831").units >= best_by_run[1]
    for run_id in (2, 3):
        constrained = phase_draft(
            pool, rules, run365.HORIZON,
            locks=runs[run_id]["locked"], excludes=runs[run_id]["excluded"],
        )  # fmt: skip
        assert constrained.units >= best_by_run[run_id]
    check("old_best_units_by_sample_run", {str(k): v for k, v in sorted(best_by_run.items())})


@pytest.mark.slow
def test_pepi_exclusion_cost(rules):
    pool = run365.pool("0831")
    model = DraftModel(DraftProblem(pool.restrict(run365.HORIZON), rules, BUDGET))
    base = model.solve()
    cost = decision_cost(model, base, PEPI, "exclude")
    assert cost.status == "optimal"
    assert cost.lp_cost_units <= cost.cost_units <= cost.patch_cost_units
    check(
        "pepi_exclude_0831",
        {"cost_units": cost.cost_units, "patch_units": cost.patch_cost_units, "base": base.units},
    )


@pytest.mark.slow
def test_transfer_sells_a_player_who_left_the_market(rules):
    """The 08-31 optimum holds Ueda, who left Scorito's market on 2026-09-01."""
    start = phase_optimum("0831")
    assert UEDA in start.squad
    plan = transfer(
        market_with_departed(start.squad), rules, start.squad, run365.HORIZON,
        t_max=2, unused_bonus=250, budget=BUDGET, unbuyable=departed(start.squad),
    )  # fmt: skip
    assert plan.info.status == "optimal"
    assert any(s.out == UEDA for s in plan.swaps)
    check(
        "transfer_0831_squad_on_0904_market",
        {"swaps": [s.__dict__ for s in plan.swaps], "gain_units": plan.gain_units},
    )


def departed(squad) -> list[int]:
    lock_market = run365.pool("0904")
    return [p for p in squad if p not in lock_market]


def market_with_departed(squad) -> Pool:
    """The lock-time market plus the roster's departed players, who now score nothing."""
    lock_market, before = run365.pool("0904"), run365.pool("0831")
    players = [*lock_market.players, *(before.player(p) for p in departed(squad))]
    xp = {
        (p.id, r): str(lock_market.xp_of(p.id, r) / 100)
        for p in lock_market.players
        for r in run365.HORIZON
    }
    return Pool.build(players, run365.HORIZON, xp)
