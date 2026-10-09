"""The match-of-the-week pick: exact expectation, ruleset-driven points, deterministic."""

from __future__ import annotations

import itertools

import numpy as np
import pytest

from engine.prediction import DIXON_COLES_RHO, pick, points, scorelines
from engine.ruleset import load_ruleset

RULES = load_ruleset("2026-27")


def brute_force(lh: float, la: float) -> tuple[int, int, float]:
    joint = scorelines(lh, la)
    outcome = {
        "h": float(np.tril(joint, -1).sum()),
        "d": float(np.trace(joint)),
        "a": float(np.triu(joint, 1).sum()),
    }
    best = None
    for h, a in itertools.product(range(11), repeat=2):
        o = "h" if h > a else ("d" if h == a else "a")
        value = 64 * (outcome[o] + float(joint[h, a]))
        if best is None or value > best[2] + 1e-9:
            best = (h, a, value)
    return best


def test_points_come_from_the_ruleset():
    # 128 for an exact score includes the 64 for the outcome (T2).
    assert points(RULES) == (64, 64)


@pytest.mark.parametrize(
    "lh,la", [(1.5, 1.1), (2.6, 0.7), (0.8, 1.9), (1.2, 1.2), (3.4, 0.4), (0.9, 0.9)]
)
def test_pick_maximizes_the_expected_points(lh, la):
    p = pick(lh, la, RULES)
    h, a, value = brute_force(lh, la)
    assert p.expected_points == pytest.approx(value, abs=1e-9)
    assert (p.home, p.away) == (h, a)
    assert p.p_home_win + p.p_draw + p.p_away_win == pytest.approx(1.0)


def test_a_strong_home_side_is_called_a_home_win():
    p = pick(2.4, 0.8, RULES)
    assert p.home > p.away
    assert p.p_outcome == pytest.approx(p.p_home_win)


def test_the_pick_is_deterministic():
    picks = {pick(1.37, 1.21, RULES) for _ in range(20)}
    assert len(picks) == 1


def test_rates_out_of_range_are_refused():
    with pytest.raises(ValueError):
        pick(0.0, 1.0, RULES)


def test_without_the_correction_it_is_plain_poisson():
    joint = scorelines(1.6, 1.1, rho=0.0)
    home = np.array([np.exp(-1.6) * 1.6**g / np.prod(range(1, g + 1)) for g in range(11)])
    away = np.array([np.exp(-1.1) * 1.1**g / np.prod(range(1, g + 1)) for g in range(11)])
    assert joint == pytest.approx(np.outer(home / home.sum(), away / away.sum()))


def test_the_correction_only_moves_the_four_low_scores():
    plain, dc = scorelines(1.6, 1.1, rho=0.0), scorelines(1.6, 1.1, rho=-0.1)
    assert dc.sum() == pytest.approx(1.0) and (dc >= 0).all()
    assert dc[0, 0] > plain[0, 0] and dc[1, 1] > plain[1, 1]
    assert dc[1, 0] < plain[1, 0] and dc[0, 1] < plain[0, 1]
    ratio = dc[2:, 2:] / plain[2:, 2:]  # every other score only shares the renormalization
    assert ratio == pytest.approx(np.full_like(ratio, ratio[0, 0]))


def test_rho_is_clamped_so_no_probability_goes_negative():
    joint = scorelines(3.0, 2.5, rho=1.0)
    assert (joint >= 0).all() and joint.sum() == pytest.approx(1.0)


def test_round_8_fey_az_stays_1_0_and_only_a_much_stronger_correction_flips_it():
    # The case that started the backtest (docs/backtest.md, 2026-10-09): odds-implied
    # rates 1.68 and 1.14. 1-0 and 2-1 are within 0.1 percentage point.
    assert DIXON_COLES_RHO == -0.03
    assert (pick(1.6797, 1.142, RULES).home, pick(1.6797, 1.142, RULES).away) == (1, 0)
    flipped = pick(1.6797, 1.142, RULES, rho=-0.13)
    assert (flipped.home, flipped.away) == (2, 1)
