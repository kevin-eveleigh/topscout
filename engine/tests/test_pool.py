from __future__ import annotations

import random

import numpy as np
import pytest

from engine.pool import Player, Pool, quantize


@pytest.mark.parametrize(
    ("points", "centi"),
    [("30.93", 3093), ("0.005", 0), ("0.015", 2), ("0.025", 2), (12.3456, 1235), ("0", 0)],
)
def test_quantize_to_centi_points_half_even(points, centi):
    assert quantize(points) == centi


def _players():
    return [
        Player(9, "GK", 1, 500_000),
        Player(3, "DEF", 2, 1_000_000),
        Player(5, "MID", 1, 2_000_000),
    ]


def test_input_order_does_not_matter():
    xp = {(9, 5): "1.5", (3, 5): "2.25", (5, 6): "3"}
    a = Pool.build(_players(), [6, 5], xp)
    shuffled = _players()
    random.Random(7).shuffle(shuffled)
    b = Pool.build(shuffled, [5, 6], xp)
    assert [p.id for p in a.players] == [3, 5, 9]
    assert a.rounds == (5, 6)
    assert np.array_equal(a.xp, b.xp)
    assert a.xp_of(3, 5) == 225 and a.xp_of(5, 5) == 0 and a.xp_of(5, 6) == 300


def test_xp_is_read_only():
    pool = Pool.build(_players(), [5], {})
    with pytest.raises(ValueError):
        pool.xp[0, 0] = 1


def test_subset_and_restrict():
    pool = Pool.build(_players(), [5, 6], {(9, 6): "4"})
    sub = pool.subset([9, 5]).restrict([6])
    assert [p.id for p in sub.players] == [5, 9]
    assert sub.rounds == (6,)
    assert sub.xp_of(9, 6) == 400


def test_rejects_unknown_positions():
    with pytest.raises(ValueError):
        Player(1, "ST", 1, 500_000)
