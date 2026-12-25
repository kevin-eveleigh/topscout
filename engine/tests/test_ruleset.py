from __future__ import annotations

import copy

import pytest

from engine.ruleset import RulesetError, from_mapping, load_ruleset

from ruleset_data import ruleset_mapping


def test_loads_the_packaged_2026_27_ruleset(rules):
    assert rules.season == "2026-27"
    assert rules.squad_size == 18
    assert rules.positions == {"GK": 2, "DEF": 5, "MID": 6, "FWD": 5}
    assert (rules.starters, rules.bench, rules.tribune) == (11, 4, 3)
    assert rules.max_per_club == 4


def test_four_super_captain_rounds(rules):
    assert rules.super_captain_rounds == {11, 17, 26, 34}
    assert [rules.captain_factor_for(r) for r in (10, 11, 17, 26, 34)] == [2, 3, 3, 3, 3]


def test_budget_is_per_half_season(rules):
    assert rules.budget_for(5) == 48_000_000
    assert rules.budget_for(17) == 48_000_000
    assert rules.budget_for(18) == 45_000_000
    assert rules.half_for(5).golden_subs.unused_bonus == 250


def test_integer_unit_weights(rules):
    assert rules.scale == 2  # a 50% bench
    assert rules.unit_weights(10) == (2, 1, 2)  # starter, bench, captain extra (x2)
    assert rules.unit_weights(11) == (2, 1, 4)  # super captain (x3)


def test_formations_cover_every_legal_shape(rules):
    shapes = rules.formations()
    assert all(sum(f) == 11 and f[0] == 1 for f in shapes)
    assert (1, 4, 4, 2) in shapes and (1, 3, 5, 2) in shapes and (1, 5, 2, 3) in shapes
    assert (1, 2, 5, 3) not in shapes  # needs at least 3 defenders
    assert len(shapes) == len(set(shapes))


def test_content_hash_is_stable_and_changes_with_content():
    data = ruleset_mapping()
    assert from_mapping(data).content_hash == load_ruleset("2026-27").content_hash
    amended = copy.deepcopy(data)
    amended["halves"][1]["free_rounds"] = [18, 22]
    amended["halves"][1]["locked_rounds"] = [23, 34]
    amended["version"] = 5
    assert from_mapping(amended).content_hash != from_mapping(data).content_hash


def test_the_t2_answers_from_v2_still_hold(rules):
    assert not rules.auto_subs
    assert dict(rules.match_of_the_week)["exact_includes_toto"] is True
    assert rules.half_for(22).free_rounds_dropped_worst == 0


def test_the_second_half_locks_at_round_22(rules):
    """v4 (owner, 2026-12-25): round 22's deadline, Friday 12 February 20:00."""
    assert rules.version == 4
    second = rules.half_for(22)
    assert second.free_rounds == (18, 21) and not second.is_locked(21)
    assert second.locked_horizon == tuple(range(22, 35))
    assert second.lock_deadline == "2027-02-12T19:00:00Z"


def test_golden_subs_open_after_the_round_that_locks_the_squad(rules):
    for number, locking in ((5, 5), (22, 22)):
        half = rules.half_for(number)
        assert [r for r in range(half.first_round, half.last_round + 1) if half.is_locking(r)] == [
            locking
        ]
        assert not half.golden_subs_open(locking - 1) and not half.golden_subs_open(locking)
        assert half.golden_subs_open(locking + 1) and half.golden_subs_open(half.last_round)


def test_amending_the_lock_round_moves_it():
    data = ruleset_mapping()
    data["halves"][1]["free_rounds"] = [18, 22]
    data["halves"][1]["locked_rounds"] = [23, 34]
    amended = from_mapping(data)
    assert not amended.half_for(22).is_locked(22)
    assert amended.half_for(22).locked_horizon == tuple(range(23, 35))


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("squad", "positions", "FWD"), 4, "squad size"),
        (("lineup", "bench"), 5, "squad size"),
        (("lineup", "auto_subs"), True, "auto-subs"),
        (("scoring", "bench"), "3/2", "role weights"),
        (("scoring", "super_captain_rounds"), [35], "outside the season"),
    ],
)
def test_rejects_inconsistent_rulesets(path, value, message):
    data = ruleset_mapping()
    node = data
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    with pytest.raises(RulesetError, match=message):
        from_mapping(data)


def test_rejects_gaps_between_halves():
    data = ruleset_mapping()
    data["halves"][1]["free_rounds"] = [19, 21]
    with pytest.raises(RulesetError):
        from_mapping(data)


def test_rounds_outside_the_season_are_errors(rules):
    with pytest.raises(RulesetError):
        rules.captain_factor_for(35)


def test_the_historical_2025_26_ruleset_used_by_the_backtests():
    old = load_ruleset("2025-26")
    assert old.super_captain_rounds == {10, 17, 28, 34}
    assert [old.budget_for(r) for r in (6, 17, 18, 34)] == [46_000_000] * 2 + [47_000_000] * 2
    assert old.unit_weights(10) == (2, 1, 4)
